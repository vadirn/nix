{
  config,
  lib,
  osConfig,
  ...
}: let
  homeDirectory = config.home.homeDirectory;
in {
  home.file.".config/opencode/opencode.json".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/opencode/opencode.json";
  home.file.".config/opencode/AGENTS.md".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/agents/AGENTS.md";
  # OpenCode has no command hooks: this plugin sends each shell call to
  # `hooky --harness opencode PreToolUse`, and hooky runs the guards listed in
  # hooky/hooks.json. Both are linked out of the store, so an edit takes effect
  # without a rebuild.
  home.file.".config/opencode/plugins/hooky".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/opencode/plugins/hooky";
  home.file.".config/opencode/plugins/direnv".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/opencode/plugins/direnv";
  xdg.configFile."hooky/opencode/hooks.json".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/opencode/hooky/hooks.json";

  # Keep OpenCode worktrees on the phobos drive on vdrn-studio, matching Codex's
  # `~/.codex/worktrees -> /Volumes/phobos/worktrees/codex` layout. Guard on the
  # existing worktrees directory so an unplugged drive never gets a ghost folder
  # on the internal disk (which would cause macOS to mount it as "phobos 1").
  home.activation.linkOpencodeWorktrees = lib.mkIf (osConfig.networking.hostName == "vdrn-studio") (
    config.lib.dag.entryAfter ["writeBoundary"] ''
      if [[ -d /Volumes/phobos/worktrees ]]; then
        target="/Volumes/phobos/worktrees/opencode"
        link="$HOME/.local/share/opencode/worktree"
        mkdir -p "$target" "$(dirname "$link")"
        if [[ ! -e "$link" && ! -L "$link" ]]; then
          ln -s "$target" "$link"
        fi
      fi
    ''
  );
}
