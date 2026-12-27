# agent-prefer-pynix, the PreToolUse hook that refuses a `nix` command that
# pynix has. Two ways into a session: ./agents.nix puts it on PATH, where
# wrapty's hooks.json names it; ./loadout.nix takes `passthru.plugin`, because
# loadout's Claude Code reads no hooks.json of croshome's.
{
  lib,
  python3,
  runCommand,
  writers,
  writeText,
  nixidae,
}:
let
  scripts = ./claude/skills/wrapty/scripts;

  # nixidae's own list of what pynix has, so the hook moves with the pin.
  commands = writeText "nix-commands.json" (
    builtins.toJSON (
      builtins.fromTOML (builtins.readFile (nixidae + "/pynix/pynix/tests/nix_commands.toml"))
    )
  );

  hook =
    writers.writePython3Bin "agent-prefer-pynix"
      {
        # E203: ruff format puts a space before the colon of a slice.
        flakeIgnore = [
          "E203"
          "E501"
        ];
      }
      (
        builtins.replaceStrings [ "@commands@" ] [ "${commands}" ] (
          builtins.readFile "${scripts}/pretooluse-prefer-pynix.py"
        )
      );

  # The hook finds its shell parser in its own directory, and allows every
  # command without it. The parser is not executable, so it adds no command
  # to PATH.
  package =
    runCommand "agent-prefer-pynix"
      {
        passthru = { inherit plugin; };
      }
      ''
        mkdir -p $out/bin
        cp ${hook}/bin/agent-prefer-pynix $out/bin/
        install -m 444 ${./claude/skills/jj-worktrees/scripts/pretooluse-block-git-write.py} \
          $out/bin/pretooluse-block-git-write.py
        # Python writes a __pycache__ beside a module it imports, here $out/bin.
        export PYTHONDONTWRITEBYTECODE=1
        ${lib.getExe python3} ${scripts}/test_prefer_pynix.py $out/bin/agent-prefer-pynix
      '';

  plugin =
    runCommand "prefer-pynix-plugin"
      {
        manifest = builtins.toJSON {
          name = "prefer-pynix";
          version = "0.1.0";
          description = "A PreToolUse hook that refuses a nix command that pynix has.";
          hooks = "./hooks/hooks.json";
        };
        hooks = builtins.toJSON {
          hooks.PreToolUse = [
            {
              matcher = "Bash";
              hooks = [
                {
                  type = "command";
                  command = "${package}/bin/agent-prefer-pynix";
                }
              ];
            }
          ];
        };
        passAsFile = [
          "manifest"
          "hooks"
        ];
      }
      ''
        mkdir -p $out/.claude-plugin $out/hooks
        cp $manifestPath $out/.claude-plugin/plugin.json
        cp $hooksPath $out/hooks/hooks.json
      '';
in
package
