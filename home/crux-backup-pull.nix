# Pulls hostinger-personal's encrypted crux backups to the phobos drive every
# morning, on vdrn-studio only. The pull script itself lives in nixos-vps
# (scripts/crux-backup-pull.sh); this module only schedules it and turns a
# failure into a notification. Its RUNBOOK.md, "Backups", explains the pull.
{
  config,
  lib,
  pkgs,
  osConfig,
  ...
}: let
  home = config.home.homeDirectory;
  log = "${home}/Library/Logs/crux-backup-pull.log";

  run = pkgs.writeText "crux-backup-pull.sh" ''
    set -uo pipefail
    # Apple's ssh comes from /usr/bin: it reads UseKeychain, and launchd's
    # ssh-agent holds the keychain passphrase. Nix adds only these three.
    export PATH=${lib.makeBinPath [pkgs.age pkgs.jq pkgs.rsync]}:/usr/bin:/bin:/usr/sbin:/sbin
    echo "== $(date '+%F %T')"
    out=$(bash ${home}/Documents/nixos-vps/scripts/crux-backup-pull.sh 2>&1)
    status=$?
    printf '%s\n' "$out"
    if ((status)); then
      # The failure line goes in as an argument, so no quoting can break it.
      /usr/bin/osascript \
        -e 'on run argv' \
        -e 'display notification (item 1 of argv) with title "Crux backup pull failed"' \
        -e 'end run' \
        "$(printf '%s\n' "$out" | tail -n 1)"
    fi
    exit "$status"
  '';
in {
  launchd.agents.crux-backup-pull = lib.mkIf (osConfig.networking.hostName == "vdrn-studio") {
    enable = true;
    config = {
      # /bin/bash, not a store path, so a privacy grant for the drive and
      # ~/Documents survives every rebuild.
      ProgramArguments = ["/bin/bash" "${run}"];
      # The box backs up at 03:00 Almaty time; launchd runs a missed slot on wake.
      StartCalendarInterval = [
        {
          Hour = 9;
          Minute = 0;
        }
      ];
      ProcessType = "Background";
      StandardOutPath = log;
      StandardErrorPath = log;
    };
  };
}
