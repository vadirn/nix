# Deploy hooky or Hooky Console from this checkout without a full
# ./rebuild.sh, which switches the whole system. Each recipe builds through
# nix, which runs the crate's tests, and installs the build in place of the
# one the last switch linked. The next ./rebuild.sh puts the flake's build
# back. Recipes run from this file's folder, so a worktree deploys its own
# tree.

# List the recipes.
default:
    @just --list

# Build hooky and link it as ~/.local/bin/hooky, which every harness calls
hooky:
    #!/usr/bin/env bash
    set -euo pipefail
    # A link, as the switch makes, so the next switch replaces it in place:
    # home/default.nix forces the path, and a plain file there would be moved
    # aside to hooky.beforeHomeManager instead. The out-link under hooky's
    # state folder roots the build, so garbage collection cannot take it while
    # it runs; a later `just hooky` moves the root to the newer build.
    root="$HOME/.local/state/hooky/build"
    mkdir -p "$(dirname "$root")"
    out="$(nix build .#hooky --out-link "$root" --print-out-paths)"
    # Landed by rename, so a hook firing mid-install finds the old binary or
    # the new one, never none.
    bin="$HOME/.local/bin/hooky"
    ln -sfn "$out/bin/hooky" "$bin.new"
    mv -f "$bin.new" "$bin"
    echo "hooky: $bin -> $(readlink "$bin")"

# Build Hooky Console, sign it and install it in ~/Applications
console:
    #!/usr/bin/env bash
    set -euo pipefail
    # As ./rebuild.sh does after a switch: the signed copy outlives the store
    # path, so the build needs no garbage-collection root.
    out="$(nix build .#hooky-console --no-link --print-out-paths)"
    bash scripts/sign-hooky-console.sh "$out"
