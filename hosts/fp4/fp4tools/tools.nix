/**
  The host-side tools `fp4.py call-test` speaks and listens with: espeak-ng
  for the phrase, whisper.cpp and its English model for the transcript.
  call.py builds this file when FP4_* variables do not name the tools.
*/
{
  pkgs ? (import ../../..).dynhetz.pkgs,
}:
let
  model = pkgs.fetchurl {
    url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.en.bin";
    hash = "sha256-xhONbVjsyDIgl+D5h8MvG+i7ChhTKj+I9zTRu/nEHl0=";
  };
in
pkgs.symlinkJoin {
  name = "fp4-call-test-tools";
  paths = [
    pkgs.espeak-ng
    pkgs.whisper-cpp
    (pkgs.runCommand "whisper-model-small-en" { } ''
      mkdir -p $out/share/whisper
      ln -s ${model} $out/share/whisper/ggml-small.en.bin
    '')
  ];
}
