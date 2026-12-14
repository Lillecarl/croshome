/**
  What the Windows guest needs for Looking Glass: Red Hat's signed IVSHMEM
  driver and the Looking Glass host app, B7 like `looking-glass-client`. The
  virtio-win ISO has no IVSHMEM driver; Looking Glass's B7 docs name this one.
  docs/shitbox-gaming-vm.md installs both with vmagent.
*/
{
  fetchurl,
  libarchive,
  looking-glass-client,
  runCommand,
}:
let
  ivshmem = fetchurl {
    url = "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/upstream-virtio/virtio-win10-prewhql-0.1-161.zip";
    hash = "sha256-6Z8VMgtWF8ZHhHdu9IAySO7+FgfW5jaUjfYY3umQndg=";
  };
  host = fetchurl {
    name = "looking-glass-host-${looking-glass-client.version}.zip";
    url = "https://looking-glass.io/artifact/${looking-glass-client.version}/host";
    hash = "sha256-wkFaWgxAXx1qqTaYa91LgGxQV0tFIXR+ETw74r4Eexs=";
  };
in
runCommand "looking-glass-guest-${looking-glass-client.version}" { nativeBuildInputs = [ libarchive ]; } ''
  mkdir -p $out
  bsdtar -xf ${ivshmem} -C $out --strip-components 2 Win10/amd64/ivshmem.inf Win10/amd64/ivshmem.cat Win10/amd64/ivshmem.sys
  bsdtar -xf ${host} -C $out looking-glass-host-setup.exe
''
