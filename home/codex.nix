{config, ...}: let
  homeDirectory = config.home.homeDirectory;
in {
  # Codex's hooks, as Claude Code's: hooks.json hands every event to hooky
  # (`hooky --harness codex <Event>`, generated from the handler list below),
  # and hooky runs the handlers listed in hooky/hooks.json. Both are linked out
  # of the store, so an edit takes effect without a rebuild.
  home.file.".codex/hooks.json".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/codex/hooks.json";
  home.file.".codex/hooks/direnv-env.py".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/codex/hooks/direnv-env.py";
  # Codex and OpenCode search ~/.agents/skills, so each folder of skills needs
  # one link here. Claude Code loads the same folders as plugins, through
  # CLAUDE_CODE_PLUGIN_DIRS in home/claude/settings.json.
  home.file.".agents/skills/vdrn".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/agents/plugins/vdrn/skills";
  home.file.".agents/skills/mac".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/agents/skills";
  xdg.configFile."hooky/codex/hooks.json".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/codex/hooky/hooks.json";
}
