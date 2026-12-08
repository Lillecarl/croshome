{ pkgs, ... }:
let
  # Homebrew 6 refuses to load a cask from a tap nobody has vouched for, and
  # `brew bundle` failing takes the whole activation with it. The tap named
  # here is the one ./fuse.nix adds; `brew trust` writes exactly this file.
  brewTrust = pkgs.writeText "homebrew-trust.json" (
    builtins.toJSON { trustedtaps = [ "macos-fuse-t/cask" ]; }
  );
in
{
  imports = [
    ../../home
    ./touchgate.nix
  ];

  home.username = "lillecarl";
  home.homeDirectory = "/Users/lillecarl";
  home.stateVersion = "26.11";

  # Both locations, because brew picks between them from the environment: it
  # uses $XDG_CONFIG_HOME/homebrew when that is set, which is the case in a
  # shell, and ~/.homebrew otherwise -- and activation runs brew under sudo,
  # which resets the environment down to PATH.
  home.file.".homebrew/trust.json".source = brewTrust;
  xdg.configFile."homebrew/trust.json".source = brewTrust;

  # See ../../modules/home/agent-machine.nix -- the machine section every harness
  # reads. Only the values that differ per machine live here.
  programs.agentMachine = {
    hostName = "macbook";
    cloneDir = "~/Dynamist";
  };

  home.packages = [
    pkgs.autossh
  ];

  # ../../modules/home/teamclaude.nix, as a launchd agent here.
  services.teamclaude.enable = true;

  # Apple's OpenSSH is built without FIDO, so its ssh-keygen cannot make or
  # use the YubiKey's ed25519-sk key ("No FIDO SecurityKeyProvider
  # specified"). Nixpkgs' OpenSSH has it built in.
  programs.ssh.package = pkgs.openssh;
}
