# runix-agent profiles. `claude` is the main Claude Code here: flags mode, so
# login, history, memory and ~/.claude.json stay in ~/.claude. croshome
# writes only ~/.claude/CLAUDE.md there (below); ./home.nix sets
# claudeCode.configDirs to [] for the rest.
# `rclaude` is the plain lillecarl example against ~/.rclaude, with its own
# login. The tools come from this configuration's inputs, and reach Claude
# Code only through each wrapper's PATH.
{
  config,
  inputs,
  pkgs,
  ...
}:
{
  imports = [ (inputs.runix-agent.outPath + "/nix/home-manager.nix") ];

  # HARVEST_TOKEN and HARVEST_ACCOUNT, as a dotenv file, for pyharvest's MCP server.
  croshome.userSecrets.harvest-env = { };

  programs.runix-agent = {
    sharedModules = [
      {
        imports = [ (inputs.runix-agent.outPath + "/examples/lillecarl/module.nix") ];
        lillecarl = {
          enable = true;
          machine = {
            hostName = "lillecarl@dynhetz";
            configuration = "/home/lillecarl/Code/croshome";
            rebuildCommand = "ai-rebuild";
            builderUser = "lillecarl";
          };
          nixidae.src = inputs.nixidae;
          phabfive.src = inputs.phabfive;
          pyedit.src = inputs.pyedit;
          pyjj.src = inputs.pyjj;
          pymux.src = inputs.pyterm;
          # services.teamclaude in ./home.nix; direct when it is down.
          teamclaude.enable = true;
        };
        pyharvest = {
          enable = true;
          envFile = config.croshome.userSecrets.harvest-env.path;
        };
      }
    ];

    profiles.rclaude = { };

    profiles.claude = {
      claude = {
        # The overlay's latest release, as before, not runix-agent's pin.
        package = pkgs.claude-code;
        wrap.mode = "flags";
      };
      # croshome's ~/.claude/CLAUDE.md (below) replaces the example's copies
      # of those files.
      lillecarl = {
        instructions.enable = false;
        machine.enable = false;
      };
    };
  };

  # The instructions stay croshome's: a generated header, then `@` imports
  # into this checkout, so an edit reaches the next session without a
  # rebuild. Claude Code expands `@` imports in ~/.claude/CLAUDE.md, which flags
  # mode still reads, but not in a CLAUDE.md under --add-dir (measured with
  # Claude Code 2.1.336), so it cannot be the profile's `instructions`.
  home.file.".claude/CLAUDE.md".text = config.programs.claudeInstructions.text;
}
