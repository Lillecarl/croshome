# Site Themes: Catppuccin's userstyles as an extension, in the desk's colours.
# Not Stylus: Stylus keeps its styles in the browser profile, where each would
# be imported by hand.
{
  lib,
  applyPatches,
  fetchFromGitHub,
  fetchurl,
  lessc,
  linkFarm,
  python3,
  runCommand,
}:
let
  userstyles = applyPatches {
    name = "catppuccin-userstyles-source";
    src = fetchFromGitHub {
      owner = "catppuccin";
      repo = "userstyles";
      rev = "1675770ba72e34ae31fdfbebbfac8a9b888414c2";
      hash = "sha256-BJQ2/73rJQV1UQw//LBEZEdTXC5ve4VzH0s4z3sPBpE=";
    };
    # claude.ai's root says data-mode="system" when it follows the system's
    # light or dark, which the style does not know.
    patches = [ ./claude-system-mode.patch ];
  };

  # What the styles import. The builder fails on one missing here. Light
  # halves compile as latte and dark ones as mocha; build.py turns the
  # sheets' palette colours into the desk's.
  remote = {
    "https://catppuccin.github.io/gitea/theme-catppuccin-latte-mauve.css" =
      "sha256-97GVzy9qjNzFkRFOl81bTz0kPNxxiThRJ5INH0JgVtg=";
    "https://catppuccin.github.io/gitea/theme-catppuccin-mocha-mauve.css" =
      "sha256-YfEvAyiGXKp7XHTAPycDEu7Pw2inkzlsPKoFjYUUBCE=";
    "https://chroma.catppuccin.com/latte-chroma-style.css" =
      "sha256-q2cJL5nSaivlqPd0hs56pH3YTFV5izJOjQXrOXWVNmo=";
    "https://chroma.catppuccin.com/mocha-chroma-style.css" =
      "sha256-UB3qSqdklEkwpr1OzRnloEkiiuLyGHFqVE8pqUlGDUE=";
    "https://prismjs.catppuccin.com/variables.important.css" =
      "sha256-YuheYDpqJ/FfPOxPdD+XioxyVGqlmkrPip7d6THoUrc=";
    "https://python.catppuccin.com/pygments/catppuccin-variables.important.css" =
      "sha256-XVji5jYxl8Cj6zqhHX/249O7x0pQh9/1ZDdNNO/IKws=";
    "https://unpkg.com/@catppuccin/highlightjs@1.0.0/css/catppuccin-variables.css" =
      "sha256-Dw6A0CRpZrZ7Cc+lQiGoX406ZzlZCH4A/TVh7D+gXj4=";
    "https://unpkg.com/@catppuccin/highlightjs@1.0.0/css/catppuccin-variables.important.css" =
      "sha256-bj/nJEOBpOnecprel/lBXDY3bBu7EmgsjJJUW4bR1Ts=";
  };

  sheets = linkFarm "catppuccin-remote-css" (
    lib.mapAttrs' (url: hash: {
      name = builtins.hashString "sha256" url;
      value = fetchurl {
        inherit url hash;
        name = "catppuccin.css";
      };
    }) remote
  );
in
runCommand "site-themes"
  {
    nativeBuildInputs = [
      lessc
      python3
    ];
  }
  ''
    python3 ${./build.py} ${userstyles} ${sheets} ${
      lib.fileset.toSource {
        root = ./.;
        fileset = lib.fileset.unions [
          ./apply.js
          ./background.js
          ./live.js
          ./palette.js
        ];
      }
    } $out
  ''
