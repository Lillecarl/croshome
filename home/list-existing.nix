# agent-list-existing, the PreToolUse hook that names a repository's caches when
# an edit adds one, and the same for queues, pools, retries, locks and limiters.
# Wired like ./prefer-pynix.nix: PATH for wrapty's hooks.json, `passthru.plugin`
# for ./loadout.nix.
{
  lib,
  callPackage,
  python3,
  ripgrep,
  runCommand,
  writers,
}:
let
  scripts = ./claude/skills/wrapty/scripts;

  hook =
    writers.writePython3Bin "agent-list-existing"
      {
        # W503: ruff format breaks a line before an operator.
        flakeIgnore = [
          "E501"
          "W503"
        ];
      }
      (
        builtins.replaceStrings [ "@rg@" ] [ (lib.getExe ripgrep) ] (
          builtins.readFile "${scripts}/pretooluse-list-existing.py"
        )
      );

  package =
    runCommand "agent-list-existing"
      {
        passthru.plugin = callPackage ./hook-plugin.nix { } {
          name = "list-existing";
          description = "A PreToolUse hook that names the existing caches, queues, pools, retries, locks and limiters when an edit adds one.";
          matcher = "Edit|Write";
          command = "${package}/bin/agent-list-existing";
        };
      }
      ''
        mkdir -p $out/bin
        cp ${hook}/bin/agent-list-existing $out/bin/
        ${lib.getExe python3} ${scripts}/test_list_existing.py $out/bin/agent-list-existing
      '';
in
package
