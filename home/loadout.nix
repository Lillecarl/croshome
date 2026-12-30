# loadout profiles, for a host whose main Claude Code is loadout's
# (dynhetz, shitbox): import this from the host's home.nix.
# `claude` is the main Claude Code: flags mode, so login, history, memory and
# ~/.claude.json stay in ~/.claude. croshome writes only ~/.claude/CLAUDE.md
# there (below).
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
  imports = [ (inputs.loadout.outPath + "/nix/home-manager.nix") ];

  # The `claude` profile brings its own claude-code, skills, plugins and
  # instructions, so croshome's claudeCode modules write nothing here.
  programs.claudeCode = {
    configDirs = [ ];
    installPackage = false;
  };
  # dynamcp, in the `claude` profile, carries wrapty's tools. With wrapty off
  # PATH, the `claude` fish function runs that profile directly.
  programs.wrapty.enable = false;
  # ../modules/home/teamclaude.nix; the profile goes direct when it is down.
  services.teamclaude.enable = true;

  # HARVEST_TOKEN and HARVEST_ACCOUNT, as a dotenv file, for pyharvest's MCP server.
  croshome.userSecrets.harvest-env = { };

  programs.loadout = {
    sharedModules = [
      {
        imports = [ (inputs.loadout.outPath + "/examples/lillecarl/module.nix") ];
        lillecarl = {
          enable = true;
          machine = {
            hostName = "${config.home.username}@${config.programs.agentMachine.hostName}";
            configuration = "/home/lillecarl/Code/croshome";
            rebuildCommand = "ai-rebuild";
            builderUser = "lillecarl";
          };
          nixidae.src = inputs.nixidae;
          phabfive.src = inputs.phabfive;
          pyedit.src = inputs.pyedit;
          pyjj.src = inputs.pyjj;
          pymux.src = inputs.pyterm;
          teamclaude.enable = true;
          pyharvest.envFile = config.croshome.userSecrets.harvest-env.path;
        };
        # On the Determinate evaluator; loadout's default is stock Nix.
        nixidae.pynix.package = pkgs.pynix;
        # Grows here until it graduates into loadout itself.
        skills.textual = ./loadout-skills/textual;
        claude.plugins.prefer-pynix =
          (pkgs.callPackage ./prefer-pynix.nix { nixidae = inputs.nixidae.outPath; }).plugin;
        claude.plugins.list-existing = (pkgs.callPackage ./list-existing.nix { }).plugin;
        # dynamcp's compact tool refuses a context under 30% of the window.
        claude.settings.env.DYNAMCP_MIN_COMPACT_PERCENT = "30";
        # office_read and office_convert, on headless LibreOffice.
        dynamcp.plugins.office.enable = true;
        # gitlab_subscribe: the first host is where group/project!1 points.
        dynamcp.plugins.gitlab = {
          enable = true;
          config.hosts = [
            "gitlab.dynamist.cloud"
            "gitlab.com"
          ];
        };
        # phorge_* tools and /phorge; tokens and cookies come from ~/.arcrc.
        dynamcp.plugins.phorge = {
          enable = true;
          config.instances = [
            "https://dynamist.phacility.com"
            "https://phorge.sg1.dynamist.cloud"
          ];
        };
        # slack_* tools and /slack, as the account in agent-slack's credentials file.
        dynamcp.plugins.slack = {
          enable = true;
          config.attribution_emoji = ":claude:";
        };
        salesGrammar.enable = true;
        standup = {
          enable = true;
          repos = [
            "~/Code/loadout"
            "~/Code/nixidae"
            "~/Code/solid-kubernetes"
          ];
          # Each address commits somewhere: Dynamist, the probono client, and
          # the GitHub identity.
          emails = [
            "carl.andersson@dynamist.se"
            "carl.andersson+probono@dynamist.se"
            "git@lillecarl.com"
          ];
          phorgeUrl = "https://dynamist.phacility.com/api/";
          # nixidae's and solid-kubernetes' lock bumps.
          skip = [
            "^Lock the sources at "
            "^flake\\.lock: "
          ];
        };
      }
    ];

    profiles.rclaude = { };

    profiles.claude = {
      claude = {
        # The overlay's latest release, as before, not loadout's pin.
        package = pkgs.claude-code;
        wrap.mode = "flags";
      };
      # croshome's ~/.claude/CLAUDE.md (below) replaces the example's copies
      # of those files.
      lillecarl = {
        instructions.enable = false;
        machine.enable = false;
      };
      # `t3`, with this profile as T3 Code's `loadout` provider instance.
      # This profile only: one `t3` on PATH, one instance id. Off: it tracks
      # upstream `main`, so a rebuild after each upstream push builds it.
      t3code.enable = false;
    };
  };

  # The instructions stay croshome's: a generated header, then `@` imports
  # into this checkout, so an edit reaches the next session without a
  # rebuild. Claude Code expands `@` imports in ~/.claude/CLAUDE.md, which flags
  # mode still reads, but not in a CLAUDE.md under --add-dir (measured with
  # Claude Code 2.1.336), so it cannot be the profile's `instructions`.
  home.file.".claude/CLAUDE.md".text = config.programs.claudeInstructions.text;
}
