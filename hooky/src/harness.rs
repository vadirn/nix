//! The agent harness that calls hooky: Claude Code, Codex or OpenCode.
//!
//! All three send the same hook JSON and read the same answers, so one binary
//! serves them; `--harness` names the caller. Claude Code and Codex call hooky
//! from their settings files. OpenCode has no command hooks: its plugin
//! (`home/opencode/plugins/hooky`) translates each shell call into Claude
//! Code's PreToolUse JSON and the answer back. Each harness has its own hooks
//! file and state file, while the log is shared and each line names its
//! harness.

use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Harness {
    Claude,
    Codex,
    Opencode,
}

impl Harness {
    pub fn parse(s: &str) -> Result<Harness, String> {
        match s {
            "claude" => Ok(Harness::Claude),
            "codex" => Ok(Harness::Codex),
            "opencode" => Ok(Harness::Opencode),
            other => Err(format!(
                "unknown harness {other}: expected claude, codex or opencode"
            )),
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Harness::Claude => "claude",
            Harness::Codex => "codex",
            Harness::Opencode => "opencode",
        }
    }

    /// This harness's file `name` in hooky's directory `dir`: Claude's where
    /// it was before hooky served more than one harness, each other one's in a
    /// folder named for it beside it.
    pub fn file(self, dir: &Path, name: &str) -> PathBuf {
        match self {
            Harness::Claude => dir.join(name),
            other => dir.join(other.name()).join(name),
        }
    }

    /// The settings file whose `hooks` hand each event to hooky, or `None`
    /// for OpenCode, whose plugin calls hooky and has no such file.
    pub fn settings_file(self, home: &Path) -> Option<PathBuf> {
        match self {
            Harness::Claude => Some(home.join(".claude/settings.json")),
            Harness::Codex => Some(home.join(".codex/hooks.json")),
            Harness::Opencode => None,
        }
    }

    /// What to do after install changed the settings file.
    pub fn reload_hint(self) -> &'static str {
        match self {
            Harness::Claude => {
                "A running Claude Code session may keep its old hooks; start a new one to load these."
            }
            Harness::Codex => {
                "Codex asks you to trust new or changed entries: review them in /hooks."
            }
            Harness::Opencode => {
                "OpenCode loads its plugin at start; restart it to pick up changes."
            }
        }
    }

    /// The arguments a settings entry puts between hooky's path and the event.
    /// Claude Code's entries name none, so they stay as they were.
    pub fn flag(self) -> Option<&'static str> {
        match self {
            Harness::Claude => None,
            Harness::Codex => Some("--harness codex"),
            Harness::Opencode => Some("--harness opencode"),
        }
    }

    /// Whether the harness honours `onFailure: "block"`, which denies a call
    /// when hooky cannot start at all. Codex documents no such field.
    pub fn blocks_on_failure(self) -> bool {
        self == Harness::Claude
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn claude_keeps_the_old_paths_and_codex_gets_a_folder() {
        let dir = Path::new("/c/hooky");
        assert_eq!(
            Harness::Claude.file(dir, "hooks.json"),
            Path::new("/c/hooky/hooks.json")
        );
        assert_eq!(
            Harness::Codex.file(dir, "state.json"),
            Path::new("/c/hooky/codex/state.json")
        );
    }

    #[test]
    fn opencode_gets_its_own_folder_and_no_settings_file() {
        let dir = Path::new("/c/hooky");
        assert_eq!(
            Harness::Opencode.file(dir, "hooks.json"),
            Path::new("/c/hooky/opencode/hooks.json")
        );
        assert_eq!(Harness::Opencode.settings_file(Path::new("/h")), None);
    }

    #[test]
    fn only_the_three_names_parse() {
        assert_eq!(Harness::parse("codex"), Ok(Harness::Codex));
        assert_eq!(Harness::parse("opencode"), Ok(Harness::Opencode));
        assert!(Harness::parse("cursor").unwrap_err().contains("cursor"));
    }
}
