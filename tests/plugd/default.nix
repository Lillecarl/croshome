/*
  plugd's module on a real system bus with polkit: the system instance
  runs the hello plugin, and the session instance runs for a lingering
  user. `alice` is in wheel (bus clients and polkit managers), `bob` is not.
*/
{ mkTest }:
mkTest {
  name = "plugd";
  phases.test = {
    script = ../plugd.py;
    after = [ "boot" ];
  };
  nodes.one = {
    imports = [ ../../modules/nixos/plugd.nix ];
    vivarium.memory = "1024M";
    services.plugd.system = {
      enable = true;
      plugins = ps: [ ps.hello ];
      settings.hello.greeting = "hej";
    };
    services.plugd.session = {
      enable = true;
      plugins = ps: [ ps.hello ];
    };
    users.users.alice = {
      isNormalUser = true;
      extraGroups = [ "wheel" ];
      linger = true;
    };
    users.users.bob.isNormalUser = true;
  };
}
