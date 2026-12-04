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
      }
    ];

    profiles.rclaude = { };

    profiles.claude = {
      claude = {
        # The overlay's latest release, as before, not runix-agent's pin.
        package = pkgs.claude-code;
        wrap.mode = "flags";
        # wrapty, until dynamcp takes over its tools: the plugin (MCP server,
        # Stop and PostToolUse hooks) from this repository, the commands from
        # programs.wrapty on the user's PATH. The `claude` fish function runs
        # this wrapper under `wrapty`.
        plugins.wrapty = ../../home/claude/skills/wrapty;
        # wrapty's compact tool reads the usage its own status line reports.
        settings.statusLine = {
          type = "command";
          command = "${pkgs.wrapty}/bin/wrapty-statusline";
        };
      };
      # croshome's ~/.claude/CLAUDE.md (below) replaces the example's copies
      # of those files.
      lillecarl = {
        instructions.enable = false;
        machine.enable = false;
        statusline.enable = false;
        compaction.enable = false;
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
