# Browser extensions domicile loads unpacked, from their GitHub release zips.
#
# Not from the Web Store: domicile installs Web Store extensions without
# recording their permissions as granted, so Chromium disables them as a
# permissions increase at every start (Lillecarl/domicile#2). An unpacked
# extension's permissions are granted when it loads.
#
# `key` is the store's public key, so each keeps its store id: Bitwarden's
# desktop app takes biometric unlock only from that id, and the id stays across
# version bumps (an unpacked id otherwise comes from its path). Each key was
# checked to hash to its id.
{ pkgs }:
let
  unpacked =
    {
      pname,
      version,
      url,
      hash,
      key,
    }:
    pkgs.runCommand "${pname}-${version}"
      {
        src = pkgs.fetchzip {
          inherit url hash;
          stripRoot = false;
        };
        nativeBuildInputs = [ pkgs.jq ];
        inherit key;
      }
      ''
        cp -r $src $out
        chmod -R u+w $out
        jq --arg key "$key" '.key = $key' $src/manifest.json > $out/manifest.json
      '';
in
{
  # ajhmfdgkijocedmfjonnpjfojldioehi. Privacy Pass tokens instead of
  # Cloudflare's challenges. Built from source: its releases carry no zip, and
  # the store's 4.0.2 has no tag. The repository's manifest key is a
  # development one, so the store's goes in instead.
  privacy-pass =
    let
      built = pkgs.buildNpmPackage {
        pname = "silk-privacy-pass-client";
        version = "4.0.2-unstable-2026-04-24";
        src = pkgs.fetchFromGitHub {
          owner = "cloudflare";
          repo = "pp-browser-extension";
          rev = "e7f036ecf8da72b007953e5e500f5d2ea02d9b17";
          hash = "sha256-c8s0ZPjwDVBI8iJMXLuiUxjvv1OH2kcABRKeMvqC9EA=";
        };
        npmDepsHash = "sha256-vV/etNbXz0DdDjWCi9+zGObHV2j2k1pmBxS/enw9ZwA=";
        npmBuildScript = "build:mv3-chromium";
        installPhase = ''
          runHook preInstall
          cp -r dist/mv3/chromium $out
          runHook postInstall
        '';
      };
    in
    pkgs.runCommand "silk-privacy-pass-client-chromium"
      {
        nativeBuildInputs = [ pkgs.jq ];
        key = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAs+4jtcLKojQjUGnB5w1pxu/NGbFaqeyjaMVSR0zgKEov2FkjMIKRsASpcGIgJV9SpJk4mAkFV1g0RwexL/c96amK+TMduH0BDe/oVC+kVD7f5JbVRZQwAC9LnElDBRW32ujY+t/BvO3K6FHgKKzevkBA+0kPKRhBb3IYVluHdqSZtT5g1EmPGfXXuddICHpi8BlnBFIYFoCneNSYL2LtrDySlhrWkTkNaBvrM32wWG7JOnJATyz4XvkapdFihfYG2GJLiE+0uY6fnWoLQIKy5qXPaXBHhIS8bx6Ge3EpX56TEWVXGc5dVqEb4GspHYUPfrqm3nrBFKNNWfH6ZjwtOQIDAQAB";
      }
      ''
        cp -r ${built} $out
        chmod -R u+w $out
        jq --arg key "$key" '.key = $key' ${built}/manifest.json > $out/manifest.json
      '';
  # nngceckbapebfimnlniiiahkandclblb
  bitwarden = unpacked rec {
    pname = "bitwarden-chromium";
    version = "2026.11.0";
    url = "https://github.com/bitwarden/clients/releases/download/browser-v${version}/bit-dist-chrome-${version}.zip";
    hash = "sha256-jeF3W3mU2DmuXj2vlkcIO1HAjOryguOfoa5njUNgwVE=";
    key = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAmqKbvreshyXRuN2gikeR1idqR6KL0Di89JZcMyD4bjJRZVmQO7aznSGSALIHzSAUGYocUYBNDOP5QAhImxXyQ1qG8+goXs93v9GzrNJETdVuCEhqBggC4/DFabryJZDiKvZ2Jl0DM7MsWdoybZPwrj70V3aJ/nVNOMkf868scNTMliwitCqqjT5baTANsG0DkZWQExD4lSXzSZHH9MEO8q0iZ7RRlNuGRBAkZgNV8FwZRsPKm/rwQ9dy3VpgLcmLp5GiMt+kAEncqKAkuRYnhVXXBsKqIyYTMjHSLkLnpfFySyOPLBdS617i/PGNiP/MT6Xy6z//v5NozUgaAZ4gJQIDAQAB";
  };
  # mlomiejdfkolichcflejclcbmpeaniij
  ghostery = unpacked rec {
    pname = "ghostery-chromium";
    version = "10.6.13";
    url = "https://github.com/ghostery/ghostery-extension/releases/download/v${version}/ghostery-chromium-${version}.zip";
    hash = "sha256-b5Xqcp6s/aX4k3e2hcAA+LxlmEi88niYhx4c5n/505A=";
    key = "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDWKbhv4tbugT5f8XlKtXmjzhsWjGX+ILAnBL9AOzUA2nYu9Y2P8PAxbOHSRKeLE9zHYD2MzsGgBE4LlLKGV7p5FhrtURBMJrkN5RooOH/RkAPbAvyfJ+sku5qgg2Ijrf10cxXqED39WsTaa4ZWnnkOXl9Y7XMGbuolzBz2m+SfSwIDAQAB";
  };
}
