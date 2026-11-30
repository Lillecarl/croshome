# Domicile as greetd's greeter: the login screen is a domicile desktop whose
# shell is ./domicile-greeter.js, built from ~/Code/domicile-svelte/greeter
# (`bun run build`, then copy greeter/dist/greeter.js here). greetd ends it
# once the session is ready, so the greeter and the session never run at once.
#
# Not in ./default.nix: it sets `programs.domicile`, which exists only beside
# domicile's own module, so a host imports both.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.domicile-greeter;
in
{
  options.services.domicile-greeter = {
    enable = lib.mkEnableOption "domicile as greetd's login screen";

    shell = lib.mkOption {
      type = lib.types.path;
      default = ./domicile-greeter.js;
      description = "The greeter's shell page.";
    };

    command = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      example = [
        "domicile"
        "/etc/domicile/shell.js"
      ];
      description = ''
        What greetd runs once the person is in. greetd joins it with spaces,
        unquoted, into a `/bin/sh -c` line, so an argument with a space or
        a newline breaks: put such a command in a script.
      '';
    };

    env = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "`NAME=value` pairs added to the session's environment.";
    };

    username = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The user filled in, so the login screen starts at the passphrase.";
    };
  };

  config = lib.mkIf cfg.enable {
    programs.domicile.enable = true;

    services.greetd = {
      enable = true;
      settings.default_session = {
        user = "greeter";
        command = "${lib.getExe' config.programs.domicile.package "domicile"} ${cfg.shell}";
      };
    };

    # Chromium keeps its profile under the home; greetd's module gives the
    # greeter none. The domicile group lets its threads take priority.
    users.users.greeter = {
      home = "/var/lib/greeter";
      createHome = true;
      extraGroups = [ "domicile" ];
    };

    environment.etc."domicile-greeter.json".text = builtins.toJSON (
      {
        inherit (cfg) command env;
      }
      // lib.optionalAttrs (cfg.username != null) { inherit (cfg) username; }
    );

    # The page reaches greetd's socket through socat.
    environment.systemPackages = [ pkgs.socat ];
  };
}
