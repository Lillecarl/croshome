{
  config,
  lib,
  selfStr,
  ...
}:
let
  # This configuration is personal, so it commits under the personal address
  # even though the default is now the work one. Add a path here to give
  # another repo the same treatment.
  personalRepos = [ selfStr ];
  personalEmail = "git@lillecarl.com";
  workEmail = "carl.andersson@dynamist.se";

  # Employee work beyond what the remote host already says: paths, each
  # covering everything under it. One repo without a rebuild:
  # `pyjj config set --repo work-identity.employee true`.
  employeeRepos = [ ];

  # ../secrets/pgp-keys.nix, written by ../secrets/pgp-create. Both entries are
  # null until that script has run once, ever, so this file has to evaluate
  # either way: `signing` is what every block below asks.
  #
  # Signing follows the same split as the address. The work key is the default
  # and the personal key covers `personalRepos`, so the key and the address on
  # a commit always name the same person. A commit signed by the work key under
  # a personal address is worse than no signature: it says the two identities
  # are one.
  pgp = import ../secrets/pgp-keys.nix;
  signing = pgp.work != null && pgp.personal != null;
in
{
  config = {
    programs.jujutsu = {
      enable = true;
      settings = {
        user.name = "lillecarl";
        # The work address, on every machine. It used to default to
        # git@lillecarl.com with only the MacBook overriding it, which meant
        # work landed under a personal address from anywhere else.
        #
        # mkDefault stays, so a host can still commit under another address.
        # The git identity below reads this value, so overriding it moves
        # both.
        user.email = lib.mkDefault workEmail;

        # pyjj picks the address by repository and clock: ./pyjj/work_identity.py
        # has the table. Read live from the checkout, so an edit to the hook
        # needs no rebuild. jj itself ignores both keys. ./pyjj/land.py adds
        # `pyjj wf land`: rebase this workspace onto main, then move main.
        pyjj.extensions = [
          "${selfStr}/home/pyjj/work_identity.py"
          "${selfStr}/home/pyjj/land.py"
        ];
        # Every new workspace gets a Git worktree, also in a repository that
        # is not colocated itself, so Git tools work in all of them. jj
        # ignores the key.
        pyjj.colocate-workspaces = true;
        work-identity = {
          hosts = [ "gitlab.dynamist.cloud" ];
          employee-repos = employeeRepos;
          personal-repos = personalRepos;
          work-email = workEmail;
          probono-email = "carl.andersson+probono@dynamist.se";
          private-email = personalEmail;
        }
        // lib.optionalAttrs signing {
          work-signing-key = pgp.work;
          probono-signing-key = pgp.work;
          private-signing-key = pgp.personal;
        };

        # jj does not read git's config for the committer identity. Checked
        # in a colocated repo: a [user] section written straight into
        # .git/config changed nothing, and jj stamped its own value on the
        # commit. So this scope is the only thing that moves the address for
        # a single repo, and the git block below is for git's benefit alone.
        "--scope" = [
          (
            {
              "--when".repositories = personalRepos;
              user.email = personalEmail;
            }
            // lib.optionalAttrs signing { signing.key = pgp.personal; }
          )
        ];
        git.private-commits = "description(glob:'private:*')";
        ui.pager = [
          "sh"
          "-c"
          "exec \${PAGER:-less -FRX}"
        ];
        merge-tools.jj-hunk = {
          program = "jj-hunk";
          edit-args = [
            "select"
            "$left"
            "$right"
          ];
        };
      }
      // lib.optionalAttrs signing {
        # `own` signs the commits this user authors and leaves everybody
        # else's signatures alone. `force` would re-sign a commit written by
        # someone else, which is a claim this configuration should not make.
        #
        # jj rewrites a commit far more often than git does, so this runs gpg
        # far more often. Measured with a counting wrapper: one gpg call per
        # snapshot that actually changed a file, one per `jj new`, and none at
        # all when nothing changed. So it is one signature per edit and not
        # one per command, which is affordable.
        #
        # It is affordable only while gpg-agent holds the passphrase, and
        # impossible once the cache expires -- true for any agent committing
        # here as much as for a person. `jj --config signing.behavior=drop` is
        # the way past it when the work is not worth a prompt.
        signing = {
          backend = "gpg";
          behavior = "own";
          key = pgp.work;
        };
      };
    };
    programs.jjui = {
      enable = true;
      settings = { };
    };
    xdg.configFile."jjui".source = config.lib.file.mkOutOfStoreSymlink "${selfStr}/home/jjui";

    programs.git = {
      enable = true;
      ignores = [
        "CLAUDE.local.md"
        "**/.claude/settings.local.json"
      ];
      settings = {
        # `//` is shallow, so `signingKey` is merged into `user` here rather
        # than added as `user.signingKey` beside this block. Written the other
        # way it replaces the whole `user` attribute and silently takes the
        # name and the address with it.
        user = {
          name = config.programs.jujutsu.settings.user.name;
          email = config.programs.jujutsu.settings.user.email;
        }
        // lib.optionalAttrs signing { signingKey = pgp.work; };
      }
      // lib.optionalAttrs signing {
        # `openpgp` is already git's default, and it is stated because the
        # value is a global that any other config file can move. A machine
        # where something set `gpg.format = ssh` would otherwise read this
        # fingerprint as a path to an ssh key and fail in a way that does not
        # name the cause.
        gpg.format = "openpgp";
        commit.gpgSign = true;
        tag.gpgSign = true;
      };

      # The same exception, for git's own sake. Nothing here uses git to
      # commit, but the address it would use should not be the work one
      # either. gitdir: needs the trailing slash to match a directory.
      includes = map (repo: {
        condition = "gitdir:${repo}/";
        contents.user = {
          email = personalEmail;
        }
        // lib.optionalAttrs signing { signingKey = pgp.personal; };
      }) personalRepos;
    };
  };
}
