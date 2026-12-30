//! Linux single-instance ownership and local activation transport.
//!
//! A lock file owns the instance; the primary listens on a per-user Unix
//! socket and secondaries forward their launch arguments to it.

use std::env;
use std::fs::{self, File, OpenOptions};
use std::hash::{Hash, Hasher};
use std::io;
use std::path::PathBuf;
use std::time::Duration;

use std::os::unix::fs::PermissionsExt;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{UnixListener, UnixStream};
use tokio::sync::mpsc;
use tokio::task::JoinHandle;
use tokio::time::{Instant, sleep, timeout};

const ORDINARY_WAIT: Duration = Duration::from_secs(5);
const RELAUNCH_WAIT: Duration = Duration::from_secs(20);
const POLL_INTERVAL: Duration = Duration::from_millis(100);

pub enum InstanceLaunch {
    Primary(PrimaryInstance),
    Forwarded,
    Unavailable,
}

pub struct PrimaryInstance {
    messages: mpsc::Receiver<Vec<u8>>,
    task: Option<JoinHandle<()>>,
    socket_path: PathBuf,
    // Keep ownership while the listener is alive.
    _lock: File,
}

impl PrimaryInstance {
    pub fn try_recv(&mut self) -> Option<Vec<u8>> {
        self.messages.try_recv().ok()
    }

    pub async fn recv(&mut self) -> Option<Vec<u8>> {
        self.messages.recv().await
    }

    pub async fn close(mut self) {
        if let Some(task) = self.task.take() {
            task.abort();
            let _ = task.await;
        }
        let _ = fs::remove_file(&self.socket_path);
    }
}

impl Drop for PrimaryInstance {
    fn drop(&mut self) {
        if let Some(task) = &self.task {
            task.abort();
        }
        let _ = fs::remove_file(&self.socket_path);
    }
}

fn writable_dir(path: &PathBuf) -> bool {
    if fs::create_dir_all(path).is_err() {
        return false;
    }
    let probe = path.join(format!(".lumen-write-{}", std::process::id()));
    match fs::File::create_new(&probe) {
        Ok(file) => {
            drop(file);
            let _ = fs::remove_file(probe);
            true
        }
        Err(_) => false,
    }
}

fn runtime_paths() -> (PathBuf, PathBuf) {
    let fallback = || {
        let mut hasher = std::collections::hash_map::DefaultHasher::new();
        env::var_os("HOME").hash(&mut hasher);
        env::temp_dir().join(format!("lumen-{:016x}", hasher.finish()))
    };
    let base = env::var_os("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .filter(|path| writable_dir(path))
        .unwrap_or_else(fallback);
    if !writable_dir(&base) {
        let _ = fs::create_dir_all(&base);
    }
    (
        base.join("Lumen.SingleInstance.lock"),
        base.join("Lumen.SingleInstance.sock"),
    )
}

async fn read_frame(stream: &mut UnixStream, max_message_bytes: usize) -> io::Result<Vec<u8>> {
    let mut len = [0_u8; 4];
    stream.read_exact(&mut len).await?;
    let len = u32::from_le_bytes(len) as usize;
    if len > max_message_bytes {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "message too large"));
    }
    let mut message = vec![0_u8; len];
    stream.read_exact(&mut message).await?;
    Ok(message)
}

async fn forward(socket_path: &PathBuf, message: &[u8], _foreground: bool) -> bool {
    let Some(mut stream) = timeout(Duration::from_millis(500), UnixStream::connect(socket_path))
        .await
        .ok()
        .and_then(Result::ok)
    else {
        return false;
    };
    let len = (message.len() as u32).to_le_bytes();
    if timeout(Duration::from_millis(500), stream.write_all(&len)).await.is_err()
        || timeout(Duration::from_millis(500), stream.write_all(message)).await.is_err()
    {
        return false;
    }
    let _ = stream.shutdown().await;
    true
}

fn serve(listener: UnixListener, max_message_bytes: usize) -> (mpsc::Receiver<Vec<u8>>, JoinHandle<()>) {
    let (tx, rx) = mpsc::channel(32);
    let task = tokio::spawn(async move {
        loop {
            let Ok((mut stream, _)) = listener.accept().await else {
                break;
            };
            let tx = tx.clone();
            tokio::spawn(async move {
                let message = timeout(
                    Duration::from_secs(1),
                    read_frame(&mut stream, max_message_bytes),
                )
                .await;
                if let Ok(Ok(message)) = message {
                    let _ = tx.send(message).await;
                }
            });
        }
    });
    (rx, task)
}

/// Acquire the instance lock or forward the launch message to the owner.
pub async fn acquire_or_forward(
    message: &[u8],
    relaunching: bool,
    foreground: bool,
    max_message_bytes: usize,
) -> InstanceLaunch {
    let (lock_path, socket_path) = runtime_paths();
    let message = &message[..message.len().min(max_message_bytes)];
    let deadline = Instant::now()
        + if relaunching {
            RELAUNCH_WAIT
        } else {
            ORDINARY_WAIT
        };
    loop {
        let Ok(lock) = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&lock_path)
        else {
            return InstanceLaunch::Unavailable;
        };
        // The elevated relaunch runs as root in the same user runtime
        // directory. Keep the lock usable by the original user afterwards.
        let _ = fs::set_permissions(&lock_path, fs::Permissions::from_mode(0o666));
        if lock.try_lock().is_ok() {
            let _ = fs::remove_file(&socket_path);
            if let Ok(listener) = UnixListener::bind(&socket_path) {
                let _ = fs::set_permissions(&socket_path, fs::Permissions::from_mode(0o666));
                let (messages, task) = serve(listener, max_message_bytes);
                return InstanceLaunch::Primary(PrimaryInstance {
                    messages,
                    task: Some(task),
                    socket_path,
                    _lock: lock,
                });
            }
        } else if forward(&socket_path, message, foreground).await {
            return InstanceLaunch::Forwarded;
        }
        if Instant::now() >= deadline {
            return InstanceLaunch::Unavailable;
        }
        sleep(POLL_INTERVAL).await;
    }
}

pub fn show_unavailable_warning() {
    eprintln!(
        "Другой экземпляр Lumen уже запущен, но не отвечает.\n\n\
         Закройте Lumen через системный трей или диспетчер процессов, затем запустите эту копию снова."
    );
}

pub fn activate_window() {
    // The UI owns its own X11/Wayland activation path. A forwarded secondary
    // only needs to deliver the message; the primary focuses itself.
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn forwards_and_reacquires_after_close() {
        let message = b"{\"command\":\"activate\"}\n";
        let InstanceLaunch::Primary(mut primary) =
            acquire_or_forward(message, false, true, 1024).await
        else {
            panic!("first launch should be primary");
        };
        assert!(matches!(
            acquire_or_forward(message, false, true, 1024).await,
            InstanceLaunch::Forwarded
        ));
        assert_eq!(
            timeout(Duration::from_secs(2), primary.recv()).await.unwrap().as_deref(),
            Some(message.as_slice())
        );
        primary.close().await;
        let InstanceLaunch::Primary(next) =
            acquire_or_forward(message, false, true, 1024).await
        else {
            panic!("owner exited; next launch should acquire");
        };
        next.close().await;
    }
}
