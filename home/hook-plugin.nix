{ runCommand }:
/**
  A Claude Code plugin that holds one PreToolUse hook, for
  `claude.plugins.<name>` in ./loadout.nix.

  # Inputs

  `name`: the plugin's name; the derivation is `<name>-plugin`.

  `description`: one sentence for the manifest.

  `matcher`: the tools the hook runs for, as in hooks.json.

  `command`: the absolute path of the hook.
*/
{
  name,
  description,
  matcher,
  command,
}:
runCommand "${name}-plugin"
  {
    manifest = builtins.toJSON {
      inherit name description;
      version = "0.1.0";
      hooks = "./hooks/hooks.json";
    };
    hooks = builtins.toJSON {
      hooks.PreToolUse = [
        {
          inherit matcher;
          hooks = [
            {
              type = "command";
              inherit command;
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
  ''
