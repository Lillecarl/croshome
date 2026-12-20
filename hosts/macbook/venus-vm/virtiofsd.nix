# virtiofsd for a macOS host: christhomas' port, the source of upstream's draft
# https://gitlab.com/virtio-fs/virtiofsd/-/merge_requests/329. It also pins
# patched vhost and vmm-sys-util crates, by commit, in its Cargo.lock.
{
  lib,
  fetchFromGitHub,
  rustPlatform,
}:
rustPlatform.buildRustPackage (finalAttrs: {
  pname = "virtiofsd";
  version = "1.14.0.2";

  src = fetchFromGitHub {
    owner = "christhomas";
    repo = "virtiofsd";
    tag = "v${finalAttrs.version}";
    hash = "sha256-nDFA2G6kgpPelQgdPhtbP9i921fpdrJa6RiskcKxo2M=";
  };
  cargoHash = "sha256-gIDAa+0TvtMA4SpGfqyG4cKMbcU/3ME/pDvmINJnyrg=";

  patches = [
    # The port read a whole directory again for each piece of a listing, and
    # skipped or repeated names when it changed in between. /nix/store has
    # over 160,000 entries and changes often.
    ./virtiofsd-macos-dir-snapshot.patch
  ];

  meta = {
    description = "vhost-user virtio-fs device backend, ported to macOS";
    homepage = "https://github.com/christhomas/virtiofsd";
    license = with lib.licenses; [
      asl20
      bsd3
    ];
    mainProgram = "virtiofsd";
    platforms = lib.platforms.darwin;
  };
})
