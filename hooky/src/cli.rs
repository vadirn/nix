//! hooky's command line: the arguments, and the files they default to.
//!
//! Each harness has its own hooks and state files (`Harness::file`), under
//! `XDG_CONFIG_HOME` and `XDG_STATE_HOME`; the log directory is shared.

use std::path::PathBuf;

use crate::harness::Harness;

pub const USAGE: &str = "\
usage: hooky [--harness NAME] [--config PATH] [--state PATH] [--log-dir PATH] <Event>
       hooky [--harness NAME] [--config PATH] settings [--bin PATH]
       hooky [--harness NAME] [--config PATH] install [--bin PATH] [--settings PATH]

  <Event>    run the handlers for one hook event; the event JSON arrives on
             stdin
  settings   print the settings `hooks` block that hands every event in the
             hooks file to hooky, calling the binary at --bin (default: this
             one, under ~/ when it sits in your home)
  install    write that block into the harness's settings file, replacing
             only its `hooks` value (default ~/.claude/settings.json, or
             ~/.codex/hooks.json for Codex); a hook there that does not call
             hooky stops it, and so does running from the Nix store without
             --bin; OpenCode has no settings file, so neither command
             serves it

  --harness  claude (default), codex or opencode: picks the default hooks
             and state files, and names the harness in the log
  --config   hooks file, Claude Code's {\"hooks\": ...} shape
             (default ~/.config/hooky/hooks.json, <harness>/hooks.json for
             the others)
  --state    handlers switched off (default ~/.local/state/hooky/state.json,
             <harness>/state.json for the others)
  --log-dir  per-day JSONL logs, shared (default ~/.local/state/hooky/log)";

/// The files hooky reads and writes for one run.
pub struct Paths {
    pub config: PathBuf,
    pub state: PathBuf,
    pub log_dir: PathBuf,
}

/// The subcommand an invocation names.
pub enum Cmd {
    Hook(String),
    Settings { bin: String },
    Install { bin: String, settings: PathBuf },
}

fn home() -> PathBuf {
    std::env::var_os("HOME")
        .filter(|h| !h.is_empty())
        .map_or_else(|| "/".into(), PathBuf::from)
}

fn xdg(var: &str, fallback: &str) -> PathBuf {
    match std::env::var_os(var) {
        Some(v) if !v.is_empty() => PathBuf::from(v),
        _ => home().join(fallback),
    }
}

/// This binary's path as a settings entry calls it: written from `~/` when
/// it sits in the home folder, since the entry's shell expands it.
fn own_path() -> Result<String, String> {
    let exe = std::env::current_exe().map_err(|e| format!("cannot find hooky's own path: {e}"))?;
    let home = home();
    Ok(match exe.strip_prefix(&home) {
        Ok(rest) if home != std::path::Path::new("/") => format!("~/{}", rest.display()),
        _ => exe.display().to_string(),
    })
}

/// `path`, unless it lies in the Nix store, where `nix run` starts hooky:
/// the next garbage collection deletes it while the entries install wrote
/// still call it.
fn outlasting(path: String) -> Result<String, String> {
    if path.starts_with("/nix/store/") {
        Err(format!(
            "hooky runs from the Nix store ({path}), which garbage collection empties; pass --bin with the path the settings should call, such as ~/.local/bin/hooky"
        ))
    } else {
        Ok(path)
    }
}

/// Whether `s` reads as a hook event name, such as `PreToolUse`.
pub fn looks_like_event(s: &str) -> bool {
    s != "settings"
        && s.starts_with(|c: char| c.is_ascii_uppercase())
        && s.chars().all(|c| c.is_ascii_alphabetic())
}

/// Reads the arguments after the program name. `Err` with an empty message
/// asks for usage; any other `Err` names what is wrong.
pub fn parse(args: &[String]) -> Result<(Paths, Harness, Cmd), String> {
    let mut harness = Harness::Claude;
    let (mut config, mut state, mut log_dir) = (None, None, None);
    let (mut bin, mut settings) = (None, None);
    let mut positional = Vec::new();
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        let mut value = |name: &str| {
            it.next()
                .cloned()
                .ok_or_else(|| format!("{name} needs a value"))
        };
        match arg.as_str() {
            "--harness" => harness = Harness::parse(&value("--harness")?)?,
            "--config" => config = Some(PathBuf::from(value("--config")?)),
            "--state" => state = Some(PathBuf::from(value("--state")?)),
            "--log-dir" => log_dir = Some(PathBuf::from(value("--log-dir")?)),
            "--bin" => bin = Some(value("--bin")?),
            "--settings" => settings = Some(PathBuf::from(value("--settings")?)),
            "-h" | "--help" => return Err(String::new()),
            flag if flag.starts_with('-') => return Err(format!("unknown flag {flag}")),
            word => positional.push(word.to_string()),
        }
    }
    let config_dir = xdg("XDG_CONFIG_HOME", ".config").join("hooky");
    let state_dir = xdg("XDG_STATE_HOME", ".local/state").join("hooky");
    let paths = Paths {
        config: config.unwrap_or_else(|| harness.file(&config_dir, "hooks.json")),
        state: state.unwrap_or_else(|| harness.file(&state_dir, "state.json")),
        log_dir: log_dir.unwrap_or_else(|| state_dir.join("log")),
    };
    let wants_settings = matches!(positional.as_slice(), [s] if s == "settings" || s == "install");
    if wants_settings && harness.settings_file(&home()).is_none() {
        return Err(format!(
            "{} has no settings file to wire: its plugin calls hooky directly",
            harness.name()
        ));
    }
    let cmd = match positional.as_slice() {
        [s] if s == "settings" && settings.is_none() => Cmd::Settings {
            bin: bin.map_or_else(own_path, Ok)?,
        },
        [s] if s == "install" => Cmd::Install {
            bin: bin.map_or_else(|| own_path().and_then(outlasting), Ok)?,
            settings: settings.unwrap_or_else(|| {
                harness
                    .settings_file(&home())
                    .expect("refused above for a harness without one")
            }),
        },
        [e] if looks_like_event(e) && bin.is_none() && settings.is_none() => Cmd::Hook(e.clone()),
        _ => return Err("expected one event name, `settings` or `install`".into()),
    };
    Ok((paths, harness, cmd))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn install_takes_no_path_from_the_nix_store() {
        let err = outlasting("/nix/store/abc-hooky-0.1.0/bin/hooky".into()).unwrap_err();
        assert!(err.contains("--bin"), "{err}");
        assert_eq!(
            outlasting("~/.local/bin/hooky".into()).as_deref(),
            Ok("~/.local/bin/hooky")
        );
    }
}
