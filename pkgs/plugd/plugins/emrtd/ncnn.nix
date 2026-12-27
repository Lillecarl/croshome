/**
  ncnn at a release newer than nixpkgs' 20250503. pnnx from 20250503 crashes
  converting the PP-OCRv5 recognizer (double free in pass_level5); the
  runtime and pnnx come from the same release so the models match.
*/
{ ncnn, fetchFromGitHub }:
ncnn.overrideAttrs (finalAttrs: {
  version = "20261020";
  src = fetchFromGitHub {
    owner = "Tencent";
    repo = "ncnn";
    tag = finalAttrs.version;
    hash = "sha256-6g2oWgBCdsFlWLP1n84z6TK24kazXLDKmYRXSRF/DVk=";
  };
})
