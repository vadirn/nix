# Caps each Cargo build on vdrn-studio. By default a build starts one compile job
# per core. This Mac also runs CI runners and agent sessions, so builds overlap,
# and three at once would start 30 jobs on 10 cores.
# CARGO_BUILD_JOBS, RUST_TEST_THREADS and `cargo build -j` still override the cap.
# A build with its own CARGO_HOME, such as crux's release job, never reads this file.
{
  lib,
  osConfig,
  ...
}:
lib.mkIf (osConfig.networking.hostName == "vdrn-studio") {
  home.file.".cargo/config.toml".text = ''
    [build]
    jobs = 3

    # `jobs` does not limit the tests a build runs, so cap their threads too.
    [env]
    RUST_TEST_THREADS = "3"
  '';
}
