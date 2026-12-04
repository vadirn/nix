{config, ...}: let
  homeDirectory = config.home.homeDirectory;
in {
  # Rex installs from its DMG and updates itself, so only its config is managed
  # here. Fonts and themes live in Rex's Settings, not in init.lua. Rex doesn't
  # watch init.lua, so run `rex config reload` after editing it.
  xdg.configFile."rex/init.lua".source = config.lib.file.mkOutOfStoreSymlink "${homeDirectory}/nix/home/rex-init.lua";
}
