//! Spaces: the window shows one harness at a time, the agent that ran hooky
//! for a line (`hooky/src/harness.rs`), as an Arc-style space. A space holds
//! the page it shows and everything its pages show: its Log's rows, hook
//! event, pick and place, its Health, its hooks file's handlers and switches,
//! and its hook events. The log and its index are one for all of them; each
//! line names its harness.

use std::ops::Range;
use std::path::{Path, PathBuf};

use rune::{Live, TextEdit};
use serde_json::Value;

use crate::hooks::{Hooks, Toggles};
use crate::index::{Index, IssueKey, Row};
use crate::outside::Outside;
use crate::replay::Replay;
use crate::{Health, Limits, Page, Screen, Selected};

/// The agent that called hooky.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Harness {
    Claude,
    Codex,
    Opencode,
}

/// Claude Code's hook events in the order the sidebar lists them: the
/// busiest first, as the design orders them. Events a hooks file adds that
/// are not here follow, in the file's order.
const CLAUDE_EVENTS: [&str; 11] = [
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "UserPromptSubmit",
    "Stop",
    "StopFailure",
    "SessionStart",
    "CwdChanged",
    "SessionEnd",
    "Notification",
    "TaskCompleted",
];

/// Codex's, as the design's Codex space lists them.
const CODEX_EVENTS: [&str; 5] = [
    "PreToolUse",
    "PostToolUse",
    "UserPromptSubmit",
    "Stop",
    "Interrupt",
];

/// OpenCode's: its plugin (`home/opencode/plugins/hooky`) hands hooky each
/// shell call as Claude Code's PreToolUse, and nothing else.
const OPENCODE_EVENTS: [&str; 1] = ["PreToolUse"];

impl Harness {
    /// In the order the sidebar's foot shows them, and ⌃1, ⌃2 and ⌃3 pick
    /// them.
    pub const ALL: [Harness; 3] = [Harness::Claude, Harness::Codex, Harness::Opencode];

    /// A log line's `harness`. A line without one is Claude Code's: hooky
    /// wrote none before it served more than one harness. A name hooky does
    /// not write is no harness, and its line shows in no space.
    pub fn parse(name: Option<&str>) -> Option<Harness> {
        match name {
            None => Some(Harness::Claude),
            Some(n) => Harness::ALL.into_iter().find(|h| h.name() == n),
        }
    }

    /// Where the sidebar's foot shows this harness, from 0.
    pub fn place(self) -> usize {
        Harness::ALL
            .iter()
            .position(|&h| h == self)
            .expect("every harness is in ALL")
    }

    /// The name hooky logs and takes after `--harness`.
    pub fn name(self) -> &'static str {
        match self {
            Harness::Claude => "claude",
            Harness::Codex => "codex",
            Harness::Opencode => "opencode",
        }
    }

    /// The space's name, as the sidebar shows it.
    pub fn title(self) -> &'static str {
        match self {
            Harness::Claude => "Claude Code",
            Harness::Codex => "Codex",
            Harness::Opencode => "OpenCode",
        }
    }

    /// This harness's copy of one of hooky's files, given Claude Code's:
    /// Claude's is that file, each other one's sits in a folder named for it
    /// beside it (`codex/`, `opencode/`), as hooky finds them.
    pub fn file(self, claude: &Path) -> PathBuf {
        match self {
            Harness::Claude => claude.to_path_buf(),
            other => {
                let dir = claude.parent().unwrap_or(Path::new(""));
                dir.join(other.name())
                    .join(claude.file_name().unwrap_or_default())
            }
        }
    }

    /// What hooky is told before the event to run as this harness: nothing
    /// for Claude Code, hooky's default, as its settings entries say it.
    pub fn args(self) -> &'static [&'static str] {
        match self {
            Harness::Claude => &[],
            Harness::Codex => &["--harness", "codex"],
            Harness::Opencode => &["--harness", "opencode"],
        }
    }

    fn event_order(self) -> &'static [&'static str] {
        match self {
            Harness::Claude => &CLAUDE_EVENTS,
            Harness::Codex => &CODEX_EVENTS,
            Harness::Opencode => &OPENCODE_EVENTS,
        }
    }

    /// The hook events hooky handles for this harness, from its hooks file,
    /// else every event this harness has.
    pub fn hook_events(self, hooks: Option<&Value>) -> Vec<String> {
        let order = self.event_order();
        let mut events: Vec<String> = hooks
            .and_then(|v| {
                v.get("hooks")?
                    .as_object()
                    .map(|m| m.keys().cloned().collect())
            })
            .unwrap_or_else(|| order.iter().map(|s| s.to_string()).collect());
        events.sort_by_key(|e| order.iter().position(|x| x == e).unwrap_or(order.len()));
        events
    }
}

/// One harness's space.
pub struct Space {
    pub harness: Harness,
    /// The screen this space shows, kept while another space shows, as
    /// the sidebar's pick in it is.
    pub screen: Screen,
    /// The Log's hook event: with one, the Log is that event's page
    /// (`Page::Event`). Kept while Health or Handlers shows, so the rows a
    /// trip there leaves are the rows it comes back to.
    pub event: Option<String>,
    /// The Log's narrowing to one handler's trouble, from Health's "Show
    /// events". Cleared by the sidebar.
    pub issue: Option<IssueKey>,
    pub events: Vec<String>,
    pub search: TextEdit,
    /// The list keeps its end in view, so new rows scroll in at the bottom.
    pub following: bool,
    /// Rows below the viewport, as the list last reported what it shows: the
    /// "↓ Latest" pill shows while there are any.
    pub below: usize,
    /// The rows the viewport showed last, by index into `rows`.
    pub visible: Range<usize>,
    /// Take the list to its end on the next frame, and follow from there.
    pub to_end: bool,
    pub rows: Vec<Row>,
    /// The row the reader picked. Only the reader changes it: new rows, a
    /// filter or a search never do.
    pub selected: Option<Selected>,
    /// Where the Log's viewport is scrolled, as Rune last drew it.
    pub scroll_y: Live<f32>,
    pub health: Health,
    pub limits: Limits,
    /// The hooks file's handlers, as the Handlers screen lists them.
    pub hooks: Hooks,
    /// The hooks projects wire beside hooky's, as the Handlers screen last
    /// read them.
    pub outside: Vec<Outside>,
    /// `state.json`, as last read or written.
    pub toggles: Toggles,
    /// The last replay, for the event picked when it ran.
    pub replay: Option<Replay>,
}

impl Space {
    pub fn new(harness: Harness, hooks: Option<&Value>, toggles: Toggles) -> Space {
        Space {
            harness,
            screen: Screen::Log,
            event: None,
            issue: None,
            events: harness.hook_events(hooks),
            search: TextEdit::new(""),
            following: true,
            below: 0,
            visible: 0..0,
            to_end: false,
            rows: Vec::new(),
            selected: None,
            scroll_y: Live::new(0.0),
            health: Health::default(),
            limits: Limits::of(hooks),
            hooks: Hooks::of(hooks),
            outside: Vec::new(),
            toggles,
            replay: None,
        }
    }

    /// The sidebar's row this space has picked.
    pub fn page(&self) -> Page<'_> {
        match (self.screen, self.event.as_deref()) {
            (Screen::Log, None) => Page::Log,
            (Screen::Log, Some(e)) => Page::Event(e),
            (Screen::Health, _) => Page::Health,
            (Screen::Handlers, _) => Page::Handlers,
        }
    }

    /// Whether the page shows handlers' switches, whose hooks file and
    /// `state.json` are read again while it does.
    pub fn shows_switches(&self) -> bool {
        matches!(self.page(), Page::Handlers | Page::Event(_))
    }

    /// Re-reads the rows for `day`, this space's filter and search. The
    /// selection stays as it is, listed or not.
    pub fn refresh(&mut self, index: &Index, day: &str) {
        self.rows = index.rows(
            day,
            self.harness,
            self.event.as_deref(),
            &self.search.text,
            self.issue.as_ref(),
        );
    }

    /// Re-reads what the Health screen shows, for `day`.
    pub fn recount(&mut self, index: &Index, day: &str) {
        self.health = Health {
            issues: index.issues(day, self.harness),
            timing: index.timing(day, self.harness),
        };
    }

    /// Whether a filter or search narrows the list.
    pub fn narrowed(&self) -> bool {
        self.event.is_some() || self.issue.is_some() || !self.search.text.trim().is_empty()
    }

    pub fn position(&self, id: i64) -> Option<usize> {
        self.rows.iter().position(|r| r.id == id)
    }

    /// The picked row is out of the list: a filter or search hides it, or the
    /// day has turned.
    pub fn hidden(&self) -> bool {
        self.selected
            .as_ref()
            .is_some_and(|s| self.position(s.id).is_none())
    }

    /// The row an arrow key moves to: the next one down or up from the picked
    /// row, or, with none picked or the picked one hidden, the first or last
    /// row on screen.
    pub fn step(&self, down: bool) -> Option<i64> {
        let last = self.rows.len().checked_sub(1)?;
        let at = self.selected.as_ref().and_then(|s| self.position(s.id));
        let i = match at {
            Some(i) if down => (i + 1).min(last),
            Some(i) => i.saturating_sub(1),
            None if down => self.visible.start.min(last),
            None => self.visible.end.saturating_sub(1).min(last),
        };
        Some(self.rows[i].id)
    }

    /// The list reported the rows its viewport shows. Rows below it stop the
    /// following; coming back down to the end follows again, pinned where it
    /// stands, so the reader steers by scrolling alone. A pick made at the end
    /// holds until rows arrive below it and the reader scrolls to them. True
    /// when something the view shows changed.
    pub fn seen(&mut self, rows: Range<usize>) -> bool {
        let below = self.rows.len().saturating_sub(rows.end);
        let was = std::mem::replace(&mut self.below, below);
        let following = self.following;
        self.visible = rows;
        if below > 0 {
            self.following = false;
        } else if was > 0 && !self.following {
            self.following = true;
            self.to_end = true;
        }
        was != below || following != self.following
    }

    /// The picked row, when it is on screen and the list is paused: the row a
    /// filter change holds in place.
    pub fn anchor(&self) -> Option<i64> {
        let id = self.selected.as_ref()?.id;
        let i = self.position(id)?;
        (!self.following && self.visible.contains(&i)).then_some(id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_other_harness_s_files_sit_in_a_folder_beside_claude_s() {
        let claude = Path::new("/c/hooky/state.json");
        assert_eq!(Harness::Claude.file(claude), claude);
        assert_eq!(
            Harness::Codex.file(claude),
            Path::new("/c/hooky/codex/state.json")
        );
        assert_eq!(
            Harness::Opencode.file(Path::new("/c/hooky/hooks.json")),
            Path::new("/c/hooky/opencode/hooks.json")
        );
    }

    #[test]
    fn a_line_without_a_harness_is_claude_s_and_an_unknown_one_is_none() {
        assert_eq!(Harness::parse(None), Some(Harness::Claude));
        for h in Harness::ALL {
            assert_eq!(Harness::parse(Some(h.name())), Some(h));
        }
        assert_eq!(Harness::parse(Some("cursor")), None);
    }

    #[test]
    fn each_harness_orders_its_own_events() {
        let codex = serde_json::json!({"hooks": {"Interrupt": [], "Stop": [], "PreToolUse": []}});
        assert_eq!(
            Harness::Codex.hook_events(Some(&codex)),
            ["PreToolUse", "Stop", "Interrupt"]
        );
        assert_eq!(Harness::Codex.hook_events(None), CODEX_EVENTS);
        assert_eq!(Harness::Claude.hook_events(None), CLAUDE_EVENTS);
        assert_eq!(Harness::Opencode.hook_events(None), ["PreToolUse"]);
    }
}
