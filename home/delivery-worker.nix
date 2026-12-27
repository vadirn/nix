# Runs the delivery worker (home/agents/scripts/delivery_worker.py): it checks an
# assigned draft, opens it and has it reviewed, with no chat open. Claude Code and
# Codex hand it work through `deliver assign`, which writes to the inbox below.
# docs: scripts/assignment-replay/worker.md
{
  config,
  lib,
  pkgs,
  osConfig,
  ...
}: let
  home = config.home.homeDirectory;
  scripts = "${home}/nix/home/agents/scripts";
  inbox = "${home}/.cache/deliver/inbox";
  log = "${home}/Library/Logs/deliver.log";
  run = pkgs.writeText "deliver-work.sh" ''
    ${pkgs.python3}/bin/python3 -B "${scripts}/deliver.py" work
    exit $?
  '';
in
  lib.mkIf (osConfig.networking.hostName == "vdrn-studio") {
    home.file.".local/bin/deliver".source = config.lib.file.mkOutOfStoreSymlink "${scripts}/deliver.py";

    # launchd can only watch a folder that exists.
    home.activation.deliverInbox = lib.hm.dag.entryBefore ["setupLaunchAgents"] ''
      run mkdir -p -m 700 "${inbox}"
    '';

    launchd.agents.deliver = {
      enable = true;
      config = {
        # /bin/bash, not a store path, as in crux-backup-pull.nix: a privacy grant
        # for ~/Documents and the phobos drive then survives every rebuild.
        ProgramArguments = ["/bin/bash" "${run}"];
        EnvironmentVariables.PATH = "${home}/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin";
        # At login, when a request arrives, and every five minutes: the Trinket
        # daemon announces no finished run, so the worker has to look.
        RunAtLoad = true;
        WatchPaths = [inbox];
        StartInterval = 300;
        StandardOutPath = log;
        StandardErrorPath = log;
      };
    };
  }
