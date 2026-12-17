#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde_json::Value;
use std::{
    io::{BufRead, BufReader, Read},
    path::Path,
    process::{Child, Command, Stdio},
    sync::{mpsc, Mutex},
    time::Duration,
};
use tauri::{
    image::Image,
    ipc::Channel,
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Manager, RunEvent, WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};

const MAX_REPLY_BYTES: u64 = 12 * 1024 * 1024;
const BACKEND_ROUTES: &[(&str, &str)] = &[
    ("GET", "/health"),
    ("GET", "/ollama"),
    ("GET", "/history"),
    ("GET", "/settings"),
    ("POST", "/settings"),
    ("POST", "/chat"),
    ("POST", "/chat/cancel"),
    ("POST", "/tools"),
    ("GET", "/memories"),
    ("POST", "/memories"),
    ("POST", "/memories/import"),
    ("POST", "/memories/page"),
    ("POST", "/approvals/memory"),
    ("POST", "/approvals/respond"),
    ("POST", "/approvals/editor"),
    ("POST", "/approvals/editor/respond"),
    ("POST", "/computer-use/stop"),
    ("GET", "/tasks"),
    ("POST", "/tasks"),
    ("POST", "/tasks/cancel"),
    ("POST", "/tasks/plan"),
    ("POST", "/tasks/approve"),
    ("POST", "/voice/transcribe"),
];

struct Backend {
    child: Child,
    port: u16,
    token: String,
}

impl Drop for Backend {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[derive(Default)]
struct AppState(Mutex<Option<Backend>>);

fn launch_backend(app: &AppHandle) -> Result<Backend, String> {
    let data_path = app.path().app_local_data_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&data_path).map_err(|e| e.to_string())?;
    let resources = app.path().resource_dir().map_err(|e| e.to_string())?;
    let packaged = resources.join("backend").join("jarvis-backend.exe");
    let mut command = if packaged.is_file() {
        Command::new(packaged)
    } else if cfg!(debug_assertions) {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let interpreter = std::env::var_os("JARVIS_PYTHON").map_or_else(
            || {
                root.join(if cfg!(windows) {
                    ".venv/Scripts/python.exe"
                } else {
                    ".venv/bin/python"
                })
            },
            std::path::PathBuf::from,
        );
        if !interpreter.is_file() {
            return Err(
                "Python backend unavailable. Run the Windows developer setup or reinstall JARVIS."
                    .into(),
            );
        }
        let mut python = Command::new(interpreter);
        python.current_dir(root).args(["-m", "jarvis.desktop"]);
        python
    } else {
        return Err("The packaged Python backend is missing. Reinstall Project JARVIS.".into());
    };

    let token = format!(
        "{}{}",
        uuid::Uuid::new_v4().simple(),
        uuid::Uuid::new_v4().simple()
    );
    let log = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(data_path.join("backend.log"))
        .map_err(|e| e.to_string())?;
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    let mut child = command
        .env("JARVIS_DESKTOP_TOKEN", &token)
        .env("JARVIS_DESKTOP_DATA", &data_path)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|e| format!("Could not start the JARVIS backend. {e}"))?;

    let stdout = child.stdout.take().expect("piped backend stdout");
    let (sender, receiver) = mpsc::sync_channel(1);
    std::thread::spawn(move || {
        let mut line = String::new();
        let result = BufReader::new(stdout).take(2048).read_line(&mut line);
        let _ = sender.send(result.map(|_| line));
    });
    let mut backend = Backend {
        child,
        port: 0,
        token,
    };
    let line = receiver
        .recv_timeout(Duration::from_secs(15))
        .map_err(|_| "The backend did not become ready. Check backend.log.".to_string())?
        .map_err(|_| "Could not read the backend startup response.".to_string())?;
    let hello: Value = serde_json::from_str(&line)
        .map_err(|_| "Invalid backend startup response. Check backend.log.".to_string())?;
    backend.port = hello
        .get("port")
        .and_then(Value::as_u64)
        .and_then(|port| u16::try_from(port).ok())
        .filter(|port| *port > 0 && hello["api_version"] == 1)
        .ok_or_else(|| "Unsupported backend startup response.".to_string())?;
    Ok(backend)
}

fn backend_credentials(app: &AppHandle) -> Result<(u16, String), String> {
    let state = app.state::<AppState>();
    let mut process = state.0.lock().map_err(|_| "Backend state unavailable.")?;
    if let Some(backend) = process.as_mut() {
        if backend
            .child
            .try_wait()
            .map_err(|e| e.to_string())?
            .is_some()
        {
            *process = None;
        }
    }
    if process.is_none() {
        *process = Some(launch_backend(app)?);
    }
    let backend = process.as_ref().ok_or("Backend unavailable.")?;
    Ok((backend.port, backend.token.clone()))
}

fn backend_request_inner(
    app: &AppHandle,
    method: &str,
    route: &str,
    body: Option<Value>,
) -> Result<Value, String> {
    if !BACKEND_ROUTES.contains(&(method, route)) {
        return Err("Request route is not available from the desktop.".into());
    }
    let (port, token) = backend_credentials(app)?;
    let client = reqwest::blocking::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(3))
        .timeout(Duration::from_secs(185))
        .build()
        .map_err(|e| e.to_string())?;
    let url = format!("http://127.0.0.1:{port}{route}");
    let builder = if method == "GET" {
        client.get(url)
    } else {
        client
            .post(url)
            .json(&body.unwrap_or_else(|| serde_json::json!({})))
    };
    let response = builder
        .bearer_auth(token)
        .send()
        .map_err(|_| "Could not reach the local backend. Choose Reconnect to retry.".to_string())?;
    let mut bytes = Vec::new();
    response
        .take(MAX_REPLY_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > MAX_REPLY_BYTES {
        return Err("The backend response exceeds the desktop limit.".into());
    }
    serde_json::from_slice(&bytes).map_err(|_| "Invalid backend response.".into())
}

#[tauri::command]
async fn backend_request(
    app: AppHandle,
    method: String,
    route: String,
    body: Option<Value>,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || backend_request_inner(&app, &method, &route, body))
        .await
        .map_err(|_| "The desktop backend call stopped unexpectedly.".to_string())?
}

#[tauri::command]
async fn stream_chat(
    app: AppHandle,
    id: String,
    text: String,
    events: Channel<Value>,
) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let (port, token) = backend_credentials(&app)?;
        let client = reqwest::blocking::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(185))
            .build()
            .map_err(|e| e.to_string())?;
        let response = client
            .post(format!("http://127.0.0.1:{port}/chat/stream"))
            .bearer_auth(token)
            .json(&serde_json::json!({ "id": id, "text": text }))
            .send()
            .map_err(|_| "Could not reach the desktop chat service.".to_string())?;
        if !response.status().is_success() {
            let mut raw = Vec::new();
            response
                .take(16_384)
                .read_to_end(&mut raw)
                .map_err(|e| e.to_string())?;
            let parsed: Value = serde_json::from_slice(&raw).unwrap_or(Value::Null);
            return Err(parsed["message"]
                .as_str()
                .unwrap_or("The desktop chat request failed.")
                .to_string());
        }
        let mut reader = BufReader::new(response.take(MAX_REPLY_BYTES));
        let mut line = Vec::new();
        while reader
            .read_until(b'\n', &mut line)
            .map_err(|e| e.to_string())?
            > 0
        {
            let event: Value =
                serde_json::from_slice(&line).map_err(|_| "Invalid chat event stream.")?;
            let terminal = matches!(
                event["event"].as_str(),
                Some("completed" | "cancelled" | "error")
            );
            events.send(event).map_err(|e| e.to_string())?;
            if terminal {
                return Ok(());
            }
            line.clear();
        }
        Err("The desktop chat stream ended before completion.".into())
    })
    .await
    .map_err(|_| "The desktop streaming task stopped unexpectedly.".to_string())?
}

fn open_chat(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn show_overlay(app: &AppHandle, visible: bool) -> Result<(), String> {
    let window = app
        .get_webview_window("overlay")
        .ok_or("Overlay unavailable.")?;
    if visible {
        window.show()
    } else {
        window.hide()
    }
    .map_err(|e| e.to_string())
}

#[tauri::command]
fn set_overlay(app: AppHandle, visible: bool) -> Result<(), String> {
    show_overlay(&app, visible)
}

#[tauri::command]
fn open_main(app: AppHandle) {
    open_chat(&app);
}

#[tauri::command]
fn startup_status(app: AppHandle) -> Result<bool, String> {
    app.autolaunch().is_enabled().map_err(|e| e.to_string())
}

#[tauri::command]
fn set_startup(app: AppHandle, enabled: bool) -> Result<(), String> {
    if cfg!(debug_assertions) {
        return Err("Startup integration is available in the installed application.".into());
    }
    let startup = app.autolaunch();
    if enabled {
        startup.enable()
    } else {
        startup.disable()
    }
    .map_err(|e| e.to_string())
}

fn tray_image() -> Image<'static> {
    let mut pixels = Vec::with_capacity(32 * 32 * 4);
    for y in 0i32..32 {
        for x in 0i32..32 {
            let distance = (x - 15).pow(2) + (y - 15).pow(2);
            let color = match distance {
                0..=36 => [228, 255, 215, 255],
                105..=196 => [173, 246, 121, 255],
                0..=196 => [37, 64, 35, 255],
                _ => [0, 0, 0, 0],
            };
            pixels.extend_from_slice(&color);
        }
    }
    Image::new_owned(pixels, 32, 32)
}

fn main() {
    let app = tauri::Builder::default()
        // Register first so a second launch exits before it starts another backend.
        .plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            if !args.iter().any(|value| value == "--tray") {
                open_chat(app);
            }
        }))
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec!["--tray"]),
        ))
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            backend_request,
            stream_chat,
            set_overlay,
            open_main,
            startup_status,
            set_startup
        ])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "Open chat", true, None::<&str>)?;
            let overlay = MenuItem::with_id(app, "overlay", "Toggle overlay", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit JARVIS", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &overlay, &quit])?;
            TrayIconBuilder::new()
                .icon(tray_image())
                .tooltip("Project JARVIS")
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => open_chat(app),
                    "overlay" => {
                        if let Some(window) = app.get_webview_window("overlay") {
                            let _ = show_overlay(app, !window.is_visible().unwrap_or(false));
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            if !std::env::args().any(|value| value == "--tray") {
                open_chat(app.handle());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("could not initialize the JARVIS desktop shell");

    app.run(|handle, event| {
        if matches!(event, RunEvent::Exit) {
            if let Ok(mut process) = handle.state::<AppState>().0.lock() {
                process.take();
            }
        }
    });
}
