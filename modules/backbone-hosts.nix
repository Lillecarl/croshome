# Every backbone loopback, its name and its ssh host key. Read by
# ./nixos/backbone.nix (/etc/hosts, ssh known hosts), by hosts/hetztop's
# resolver for the macbook, and by hosts/macbook. `<host>.bb.internal` is the
# name; `.internal` is reserved for private use (ICANN, 2024).
{
  domain = "bb.internal";
  hosts = {
    dynhetz = {
      address = "10.44.0.1";
      hostKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBLqbOegjdwBDGBsxvt+eOjVPFVZShh2R3F8FHa3Ibmd";
    };
    hetztop = {
      address = "10.44.0.2";
      hostKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIM84ek07rVn/Bj5dvmrhk96xpzbR+FUVu3ob8rmBV9VX";
    };
    shitbox = {
      address = "10.44.0.3";
      hostKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAUmhT3THV21iW0N8L8jx0DhOMkVHcJGF6I5tXeeBx6F";
    };
    # A leaf behind hetztop, no BGP: hosts/hetztop/backbone.nix.
    macbook = {
      address = "10.44.0.4";
      hostKey = null;
    };
    # A leaf behind hetztop, no BGP: hosts/fp4/backbone.nix.
    fp4 = {
      address = "10.44.0.5";
      hostKey = null;
    };
  };
}
