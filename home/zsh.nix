{
  lib,
  osConfig,
  ...
}: {
  programs.zsh = {
    enable = true;
    autosuggestion.enable = true;
    syntaxHighlighting.enable = true;

    sessionVariables = {
      LANG = "en_US.UTF-8";
      LC_ALL = "en_US.UTF-8";
      NPM_CONFIG_PREFIX = "$HOME/.npm-global";
      # No RUSTUP_HOME: the toolchain comes from home.packages, not rustup.
      # CARGO_HOME stays — it is where cargo caches the registry and build
      # credentials, which is independent of how rustc got installed.
      CARGO_HOME = "$HOME/.cargo";
      XDG_CONFIG_HOME = "$HOME/.config";
      EDITOR = "zed --wait";
      DOCKER_HOST = "unix://$HOME/.orbstack/run/docker.sock";
      USE_BUILTIN_RIPGREP = "0";
      # The Secure Enclave identity, so every decrypt asks for Touch ID. It
      # opens nothing from a shell that cannot show the prompt.
      SOPS_AGE_KEY_FILE = "$HOME/.config/sops/age/se.txt";
    };

    # Lands in ~/.zshenv, so every zsh reads it, scripts included. These tools
    # copy files out of their cache, so the cache can sit on another volume.
    # pnpm, bun and uv stay put: they link cached files into each project, and
    # a link cannot cross volumes, so projects on this disk would get copies.
    # The check runs at shell start. If phobos is unplugged, writing to
    # /Volumes/phobos would create a folder on this disk, and the drive would
    # then mount as "phobos 1". The caches folder is absent in that case, so
    # each tool falls back to its default location.
    # Only vdrn-studio has the phobos drive attached, so other hosts skip this.
    envExtra = lib.optionalString (osConfig.networking.hostName == "vdrn-studio") ''
      if [[ -d /Volumes/phobos/caches ]]; then
        # Cargo keeps intermediate build files here, one folder per workspace.
        # Final binaries stay in each project's target/.
        export CARGO_BUILD_BUILD_DIR="/Volumes/phobos/caches/cargo-build/{workspace-path-hash}"
        export NPM_CONFIG_CACHE="/Volumes/phobos/caches/npm"
        export YARN_CACHE_FOLDER="/Volumes/phobos/caches/yarn"
        export YARN_GLOBAL_FOLDER="/Volumes/phobos/caches/yarn-berry"
        export HF_HOME="/Volumes/phobos/caches/huggingface"
        export PUPPETEER_CACHE_DIR="/Volumes/phobos/caches/puppeteer"
      fi
    '';

    localVariables = {
      ZSH_AUTOSUGGEST_STRATEGY = ["history" "completion"];
      DISABLE_AUTO_TITLE = "true";
    };

    oh-my-zsh = {
      enable = true;
      plugins = [
        "git"
        "tmux"
      ];
    };

    # Lands in ~/.zprofile. A login shell reads it and skips .zshrc, so an app
    # launched from Finder that runs `zsh -lc` still finds Homebrew's tools.
    # The OrbStack and Obsidian lines come over from the unmanaged .zprofile.
    profileExtra = ''
      # Added by OrbStack: command-line tools and integration
      source ~/.orbstack/shell/init.zsh 2>/dev/null || :

      # Added by Obsidian
      export PATH="$PATH:/Applications/Obsidian.app/Contents/MacOS"

      eval $(brew shellenv)
    '';

    initContent = ''
      ssh-add --apple-use-keychain ~/.ssh/github 2> /dev/null
      ssh-add --apple-use-keychain ~/.ssh/bitbucket 2> /dev/null
      ssh-add --apple-use-keychain ~/.ssh/vultr 2> /dev/null

      if [ -z "$CLAUDECODE" ]; then
        eval "$(zoxide init --cmd cd zsh)"
      fi

      # `$HOME/.cargo/bin` is deliberately absent: it holds only rustup's shim
      # farm, and cargo installs nothing there under this setup. Leaving it on
      # PATH would let a stale shim shadow the nixpkgs toolchain.
      export PATH="$HOME/.local/bin:$HOME/.bun/bin:$HOME/.npm-global/bin:$PATH"

      _set_tab_title() { print -Pn "\e]0;%1~\a" }
      precmd_functions+=(_set_tab_title)
      chpwd_functions+=(_set_tab_title)

      # True when macOS is in Dark mode. AppleInterfaceStyle is unset in Light
      # mode, so the read fails and the test is false.
      _macos_is_dark() {
        [[ "$(defaults read -g AppleInterfaceStyle 2>/dev/null)" == "Dark" ]]
      }

      lg() {
        local cfg="$HOME/.config/lazygit/config.yml"
        _macos_is_dark || cfg="$HOME/.config/lazygit/light.yml"
        export LAZYGIT_NEW_DIR_FILE=~/.lazygit/newdir
        LG_CONFIG_FILE="$cfg" command lazygit "$@"
        if [ -f $LAZYGIT_NEW_DIR_FILE ]; then
          cd "$(cat $LAZYGIT_NEW_DIR_FILE)"
          rm -f $LAZYGIT_NEW_DIR_FILE > /dev/null
        fi
      }

      # git worktree helpers (fzf-backed, no TUI). Create lives under
      # $WT_ROOT (default ~/Documents/worktrees/<repo>/<branch>).
      wt() {
        emulate -L zsh
        local dir=$(git worktree list 2>/dev/null | fzf --height 40% --reverse --prompt 'cd> ' | awk '{print $1}')
        [[ -n $dir ]] && cd "$dir"
      }

      wtp() {
        emulate -L zsh
        local dir=$(git worktree list 2>/dev/null | fzf --height 40% --reverse --prompt 'copy> ' | awk '{print $1}')
        [[ -n $dir ]] && printf %s "$dir" | pbcopy && print "copied: $dir"
      }

      wtc() {
        emulate -L zsh
        local branch=$1 base=''${2:-HEAD} top dir
        [[ -n $branch ]] || { print -u2 'usage: wtc <branch> [base-ref]'; return 1 }
        top=$(git rev-parse --show-toplevel 2>/dev/null) || { print -u2 'wtc: not in a git repo'; return 1 }
        dir=''${WT_ROOT:-$HOME/Documents/worktrees}/''${top:t}/$branch
        mkdir -p "''${dir:h}"
        if git show-ref --verify --quiet "refs/heads/$branch"; then
          git worktree add "$dir" "$branch" || return
        else
          git worktree add -b "$branch" "$dir" "$base" || return
        fi
        cd "$dir"
      }

      wtd() {
        emulate -L zsh
        local dir=$(git worktree list 2>/dev/null | fzf --height 40% --reverse --prompt 'remove> ' | awk '{print $1}')
        [[ -n $dir ]] || return
        git worktree remove "$dir" && print "removed: $dir"
      }

      alias v='nvim'

      # Terseness for the distill-text CLI lives here, not in the binary name:
      # distill-text stays greppable and self-describing on PATH.
      alias dn='distill-text'

      alias gtimeout='timeout'

      # Render markdown through oxfmt so prose wraps correctly. glamour (glow's
      # renderer) mis-breaks hyphenated words when it wraps; oxfmt reflows the
      # source at its print width, and `glow -w 0` prints that verbatim instead
      # of re-wrapping. The reflow is dry (stdin -> stdout), so source files stay
      # as written on disk — autoformat sends `.md` to mdformat, which rewrites
      # line endings, blank-line gaps, table padding, and list markers and moves
      # nothing else. Non-markdown, TUI, and multi-arg calls fall through to
      # plain `glow -w 0`.
      glow() {
        emulate -L zsh
        local cfg="$HOME/nix/home/oxfmt-prose-wrap.json"
        if [[ $# -eq 1 && -f $1 && $1 == *.md && -r $cfg ]]; then
          local out
          if out=$(command oxfmt --stdin-filepath="$1" -c "$cfg" <"$1" 2>/dev/null) && [[ -n $out ]]; then
            print -r -- "$out" | command glow -w 0
            return
          fi
        fi
        command glow -w 0 "$@"
      }

      tt() {
        local depth="''${1:-3}"
        shift 2>/dev/null
        local args=(--tree --group-directories-first -L "$depth" --ignore-glob .git --ignore-glob node_modules --ignore-glob .direnv)
        for p in "$@"; do
          args+=(--ignore-glob "$p")
        done
        eza "''${args[@]}" | less -FRNX
      }

      tmpclean() {
        local days="''${1:-7}"
        find /tmp/claude* -mtime +"$days" -type f -delete 2>/dev/null
        # Per-session directories of the /git skill, emptied by the line above.
        find /tmp/claude -mindepth 1 -type d -empty -delete 2>/dev/null
      }

      cl() { claude --continue || claude; }
      cln() { claude; }
      clw() { claude --worktree "wt-$(date +%Y-%m-%d-%H-%M-%S)"; }

      fif() {
        local rg='rg --column --line-number --no-heading --color=always --smart-case'
        fzf --ansi --disabled --query "''${1:-}" \
            --bind "start:reload:''${rg} {q}" \
            --bind "change:reload:''${rg} {q}" \
            --delimiter : \
            --preview 'rg --pretty --context 3 -- {q} {1} 2>/dev/null || cat {1}' \
            --bind 'enter:become(nvim +{2} -- {1})'
      }

      git-cleanup() {
        echo '--- pruning stale remote-tracking refs ---'
        git remote prune origin
        echo '--- deleting local branches whose upstream is gone ---'
        git for-each-ref --format='%(refname:short) %(upstream:track) %(worktreepath)' refs/heads \
          | awk '$2 == "[gone]" && $3 == "" { print $1 }' \
          | xargs -I B git branch -D "B"
        echo '--- deleting local branches of merged pull requests ---'
        # A squash merge keeps a branch's commits off the default branch.
        # A push from a sandbox may record no upstream. So ask GitHub instead:
        # a branch whose tip is a merged PR's head holds nothing that PR left out.
        # A branch still on origin stays, such as main after a release PR.
        local merged b sha
        if command -v gh >/dev/null \
          && merged=$(gh pr list --state merged --limit 1000 \
            --json headRefName,headRefOid --jq '.[] | "\(.headRefName) \(.headRefOid)"'); then
          git for-each-ref --format='%(refname:short) %(objectname) %(worktreepath)' refs/heads \
            | awk 'NF == 2' \
            | while read -r b sha; do
                git show-ref -q --verify "refs/remotes/origin/$b" && continue
                grep -qxF "$b $sha" <<< "$merged" && git branch -D "$b"
              done
        else
          echo 'skipped: gh could not list merged pull requests.'
        fi
        echo '--- deleting local branches already on the default branch ---'
        # Leftovers of a copied or renamed branch: no upstream, no worktree, and
        # merging them into origin's default branch leaves its tree unchanged.
        # The tree check also catches a squash merge whose lines no later commit rewrote.
        local base default
        if base=$(git rev-parse -q --verify refs/remotes/origin/HEAD); then
          default=$(git symbolic-ref --short refs/remotes/origin/HEAD)
          git for-each-ref --format='%(refname:short) %(upstream) %(worktreepath)' refs/heads \
            | awk -v d="$default" 'NF == 1 && ("origin/" $1) != d { print $1 }' \
            | while read -r b; do
                [[ $(git merge-tree --write-tree "$base" "refs/heads/$b" 2>/dev/null) == $(git rev-parse "$base^{tree}") ]] \
                  && git branch -D "$b"
              done
        else
          echo 'skipped: origin/HEAD is not set. Run `git remote set-head origin -a`.'
        fi
        echo '--- removing config sections of deleted branches ---'
        # A sandboxed rename or delete can leave its [branch "x"] section behind.
        git config --local --name-only --get-regexp '^branch\.' \
          | sed -nE 's/^branch\.(.+)\.[^.]+$/\1/p' | sort -u \
          | while read -r b; do
              git show-ref -q --verify "refs/heads/$b" \
                || { git config --local --remove-section "branch.$b" && echo "Removed config section branch.$b"; }
            done
        echo '--- garbage-collecting rerere cache ---'
        git rerere gc
      }
    '';
  };
}
