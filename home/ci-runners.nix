# Runs the GitHub Actions runners on vdrn-studio below the apps in use. The
# runner's own installer, `./svc.sh install`, starts them at an app's priority.
# One busy runner hardly shows, but three at once left other work a third of its
# speed in a test. At the utility priority it kept 90%, because a job gives way
# to other work and still uses the cores left idle.
#
# Each agent keeps the name `svc.sh install` gives it. So a rebuild replaces that
# installer's file, and two copies of one runner never start. Registering a
# runner stays a step by hand: see docs/ci-runner.md in crux.
{
  config,
  lib,
  osConfig,
  ...
}: let
  home = config.home.homeDirectory;
  projects = "/Volumes/phobos/projects";
  # Each repository, and the folder its runner is registered in.
  runners = {
    crux = "${projects}/actions-runner-crux";
    writer-harness = "${projects}/actions-runner";
    bloody-prs = "${projects}/actions-runner-bloody-prs";
  };

  agent = repository: folder: let
    label = "actions.runner.vadirn-${repository}.vdrn-studio";
    logs = "${home}/Library/Logs/${label}";
  in
    lib.nameValuePair "ci-runner-${repository}" {
      enable = true;
      config = {
        Label = label;
        # Children inherit the priority, so it holds for all a job starts.
        ProgramArguments = ["/usr/sbin/taskpolicy" "-c" "utility" "/bin/bash" "${folder}/runsvc.sh"];
        WorkingDirectory = folder;
        EnvironmentVariables.ACTIONS_RUNNER_SVC = "1";
        RunAtLoad = true;
        # As svc.sh sets them. "Interactive" lifts launchd's own limits, which
        # leaves taskpolicy as the only one.
        ProcessType = "Interactive";
        SessionCreate = true;
        StandardOutPath = "${logs}/stdout.log";
        StandardErrorPath = "${logs}/stderr.log";
      };
    };
in {
  launchd.agents = lib.mkIf (osConfig.networking.hostName == "vdrn-studio") (lib.mapAttrs' agent runners);
}
