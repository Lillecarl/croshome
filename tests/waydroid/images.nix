/*
  Waydroid's official x86_64 images, from the same dates as the arm64 ones
  the phone runs. VANILLA: no Google apps.
*/
{
  fetchurl,
  runCommand,
  unzip,
}:
let
  fetch =
    {
      kind,
      path,
      name,
      hash,
    }:
    fetchurl {
      inherit name;
      url = "https://downloads.sourceforge.net/project/waydroid/images/${kind}/${path}/${name}";
      sha256 = hash;
    };
  system = fetch {
    kind = "system";
    path = "lineage/waydroid_x86_64";
    name = "lineage-20.0-20260927-VANILLA-waydroid_x86_64-system.zip";
    hash = "053552725bf4ae25e2d3f7e6f1947203294aa9d73dc17fe1f3abe646e5d3bd8a";
  };
  vendor = fetch {
    kind = "vendor";
    path = "waydroid_x86_64";
    name = "lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip";
    hash = "91663c337013145208b6c533d7e1fa2a915a9864ddc8fc56966f40cd759648ac";
  };
in
runCommand "waydroid-images-x86_64" { nativeBuildInputs = [ unzip ]; } ''
  mkdir $out
  unzip ${system} system.img -d $out
  unzip ${vendor} vendor.img -d $out
''
