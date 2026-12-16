/*
  Domicile as greetd's login screen, on a 2D virtio-gpu screen: the
  greeter shows, a wrong passphrase is refused on screen, the right one
  starts alice's session, and greetd ends the greeter.

  The session is a script that records who it runs as, not a second
  desktop: what is under test is the handover, not domicile itself.
*/
{ mkTest, inputs }:
mkTest {
  name = "domicile-greeter";
  backend = "qemu";
  phases.login = {
    script = ../domicile-greeter.py;
    after = [ "boot" ];
  };

  nodes.desk =
    { pkgs, ... }:
    let
      session = pkgs.writeShellScript "test-session" ''
        env > /tmp/session-env
        id -un > /tmp/session-started
        exec sleep infinity
      '';
    in
    {
      imports = [
        inputs.domicile.nixosModules.default
        ../../modules/nixos/domicile-greeter.nix
      ];

      vivarium = {
        display = {
          enable = true;
          width = 1280;
          height = 800;
        };
        memory = "4096M";
        cpus = 4;
      };

      services.domicile-greeter = {
        enable = true;
        command = [ "${session}" ];
        debugEnv = [ "GREETER_DEBUG=1" ];
      };

      users.users.alice = {
        isNormalUser = true;
        password = "hunter2";
      };

      fonts.enableDefaultPackages = true;
    };
}
