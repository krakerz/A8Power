//! A8Power Desktop Mode side-overlay, system tray, and InputPlumber QAM listener.

mod input;
mod ipc;
mod state;
mod surface;
mod theme;
mod tray;
mod ui;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use signal_hook::consts::{SIGINT, SIGTERM};
use signal_hook::flag;

use crate::input::{
    restore_intercept_mode, spawn_daemon_gamepad_listener, spawn_input_listener,
    spawn_stick_scroll_listener, RepeatTracker,
};
use crate::ipc::IpcClient;
use crate::state::{sample_state, AppViewModel, ClawState, UiAction};
use crate::surface::{run_surface, write_screenshots, SurfaceRuntime};
use crate::tray::{send_control_command, spawn_control_listener, spawn_tray};

enum CliMode {
    Run { start_open: bool },
    Screenshot(PathBuf),
    ControlSent,
}

fn parse_cli() -> Result<CliMode, String> {
    let mut args = std::env::args().skip(1);
    let mut start_open = false;

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--screenshot" => {
                let dir = args
                    .next()
                    .ok_or_else(|| "--screenshot requires an output directory".to_owned())?;
                return Ok(CliMode::Screenshot(PathBuf::from(dir)));
            }
            "--toggle" => {
                if send_control_command("toggle") {
                    return Ok(CliMode::ControlSent);
                }
                start_open = true;
            }
            "--show" => {
                if send_control_command("show") {
                    return Ok(CliMode::ControlSent);
                }
                start_open = true;
            }
            "--hide" => {
                let _ = send_control_command("hide");
                return Ok(CliMode::ControlSent);
            }
            "--quit" => {
                let _ = send_control_command("quit");
                return Ok(CliMode::ControlSent);
            }
            "--help" | "-h" => {
                println!(
                    "a8power-desktop [--toggle | --show | --hide | --quit | --screenshot <dir>]"
                );
                return Ok(CliMode::ControlSent);
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }

    Ok(CliMode::Run { start_open })
}

fn main() {
    let mode = match parse_cli() {
        Ok(m) => m,
        Err(err) => {
            eprintln!("a8power-desktop: {err}");
            std::process::exit(2);
        }
    };

    match mode {
        CliMode::ControlSent => {}
        CliMode::Screenshot(dir) => match write_screenshots(&dir) {
            Ok(paths) => {
                for p in paths {
                    println!("{p}");
                }
            }
            Err(err) => {
                eprintln!("a8power-desktop: {err}");
                std::process::exit(1);
            }
        },
        CliMode::Run { start_open } => {
            if let Err(err) = run_daemon(start_open) {
                restore_intercept_mode();
                eprintln!("a8power-desktop: {err}");
                std::process::exit(1);
            }
        }
    }
}

fn run_daemon(start_open: bool) -> Result<(), String> {
    let stop = Arc::new(AtomicBool::new(false));
    let _ = flag::register(SIGINT, Arc::clone(&stop));
    let _ = flag::register(SIGTERM, Arc::clone(&stop));

    let initial_state = sample_state();
    let shared_state: Arc<Mutex<ClawState>> = Arc::new(Mutex::new(initial_state.clone()));
    let overlay_open = Arc::new(AtomicBool::new(start_open));
    let state_gen = Arc::new(AtomicU64::new(0));

    let (state_tx, state_rx) = mpsc::channel::<(ClawState, bool)>();
    let (error_tx, error_rx) = mpsc::channel::<String>();
    let (action_tx, action_rx) = mpsc::channel::<UiAction>();
    let (control_tx, control_rx) = mpsc::channel();
    let (gamepad_tx, gamepad_rx) = mpsc::channel();

    // Poll daemon state every 1s in the background without blocking rendering.
    let ipc = IpcClient::new();
    let sock_path = ipc.sock_path().to_path_buf();
    {
        let stop_poll = Arc::clone(&stop);
        let ipc_poll = ipc.clone();
        let tx = state_tx.clone();
        let shared = Arc::clone(&shared_state);
        let gen_poll = Arc::clone(&state_gen);
        thread::spawn(move || {
            while !stop_poll.load(Ordering::Relaxed) {
                let gen_before = gen_poll.load(Ordering::Acquire);
                match ipc_poll.get_state() {
                    Ok(st) => {
                        if gen_poll.load(Ordering::Acquire) == gen_before {
                            if let Ok(mut guard) = shared.lock() {
                                *guard = st.clone();
                            }
                            let _ = tx.send((st, true));
                        }
                    }
                    Err(_) => {
                        if gen_poll.load(Ordering::Acquire) == gen_before {
                            let fallback = shared
                                .lock()
                                .map(|g| g.clone())
                                .unwrap_or_else(|_| sample_state());
                            let _ = tx.send((fallback, false));
                        }
                    }
                }
                thread::sleep(Duration::from_secs(1));
            }
        });
    }

    // Execute user/gamepad/tray mutations against a8powerd on a worker thread.
    {
        let stop_act = Arc::clone(&stop);
        let tx = state_tx;
        let err_tx = error_tx;
        let shared = Arc::clone(&shared_state);
        let gen_act = Arc::clone(&state_gen);
        thread::spawn(move || {
            while !stop_act.load(Ordering::Relaxed) {
                match action_rx.recv_timeout(Duration::from_millis(200)) {
                    Ok(action) => {
                        let my_gen = gen_act.fetch_add(1, Ordering::AcqRel) + 1;
                        let cur = shared
                            .lock()
                            .map(|g| g.clone())
                            .unwrap_or_else(|_| sample_state());
                        match ipc.execute_action(&action, &cur) {
                            Ok(reply) if reply.ok => {
                                if let Some(new_state) = reply.state {
                                    if gen_act.load(Ordering::Acquire) == my_gen {
                                        if let Ok(mut guard) = shared.lock() {
                                            *guard = new_state.clone();
                                        }
                                        let _ = tx.send((new_state, true));
                                    }
                                }
                            }
                            Ok(reply) => {
                                let msg = reply
                                    .error
                                    .as_deref()
                                    .map(str::trim)
                                    .filter(|s| !s.is_empty())
                                    .unwrap_or("unknown error");
                                eprintln!("a8power-desktop: action rejected: {msg}");
                                let _ = err_tx.send(msg.to_owned());
                            }
                            Err(err) => {
                                let msg = err.trim();
                                eprintln!("a8power-desktop: action failed: {msg}");
                                if !msg.is_empty() {
                                    let _ = err_tx.send(msg.to_owned());
                                }
                            }
                        }
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
        });
    }

    let last_cancel: Arc<Mutex<Option<Instant>>> = Arc::new(Mutex::new(None));
    let dpad_repeat: Arc<Mutex<RepeatTracker>> = Arc::new(Mutex::new(RepeatTracker::new()));
    let _ctl = spawn_control_listener(control_tx.clone(), Arc::clone(&stop), || {});
    let _input = spawn_input_listener(
        gamepad_tx.clone(),
        Arc::clone(&overlay_open),
        Arc::clone(&last_cancel),
        Arc::clone(&dpad_repeat),
        Arc::clone(&stop),
        || {},
    );
    let _daemon_pad = spawn_daemon_gamepad_listener(
        sock_path,
        gamepad_tx.clone(),
        Arc::clone(&overlay_open),
        last_cancel,
        Arc::clone(&stop),
        || {},
    );
    let _stick = spawn_stick_scroll_listener(
        gamepad_tx,
        Arc::clone(&overlay_open),
        Arc::clone(&dpad_repeat),
        Arc::clone(&stop),
        || {},
    );
    let _tray = spawn_tray(
        action_tx.clone(),
        control_tx,
        Arc::clone(&shared_state),
        Arc::clone(&stop),
        Arc::new(|| {}),
    );

    let reduced_motion = std::env::var("A8POWER_REDUCED_MOTION")
        .map(|v| v == "1" || v.eq_ignore_ascii_case("true"))
        .unwrap_or(false);

    let vm = AppViewModel {
        state: initial_state,
        open: start_open,
        connected: false,
        reduced_motion,
        ..AppViewModel::default()
    };

    let result = run_surface(SurfaceRuntime {
        vm,
        state_rx,
        error_rx,
        shared_state,
        action_tx,
        control_rx,
        gamepad_rx,
        overlay_open,
        dpad_repeat,
        stop: Arc::clone(&stop),
    });

    stop.store(true, Ordering::Relaxed);
    restore_intercept_mode();
    result
}
