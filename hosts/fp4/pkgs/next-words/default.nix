# The keyboard's word data, per language: the 50k most common words in
# OpenSubtitles 2018 (hermitdave/FrequencyWords) and, for each of the 20k
# most common, the 16 words that most often follow it and how often, counted in the same
# subtitles (OPUS OpenSubtitles v2018 mono). Content CC-BY-SA-4.0 / OPUS.
#
# Plain data, so it builds with the host's packages, not the phone's: the
# count takes minutes natively and far longer under emulation.
{
  lib,
  fetchurl,
  runCommand,
  python3,
}:
let
  python = python3.withPackages (ps: [ ps.numpy ]);
  language =
    {
      code,
      listHash,
      corpusHash,
      # English is 3.6 GB; its first 500 MB is plenty for 16 followers a word.
      corpusBytes ? null,
    }:
    rec {
      wordList = fetchurl {
        url = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/525f9b560de45753a5ea01069454e72e9aa541c6/content/2018/${code}/${code}_50k.txt";
        hash = listHash;
      };
      corpus = fetchurl {
        name = "opensubtitles-2018-${code}${lib.optionalString (corpusBytes != null) "-head"}.txt.gz";
        url = "https://object.pouta.csc.fi/OPUS-OpenSubtitles/v2018/mono/${code}.txt.gz";
        # A header: fetchurl resumes with --continue-at, which curl's --range refuses.
        curlOptsList = lib.optionals (corpusBytes != null) [
          "--header"
          "Range: bytes=0-${toString (corpusBytes - 1)}"
        ];
        hash = corpusHash;
      };
      nextWords = runCommand "next-words-${code}.tsv" { } ''
        ${lib.getExe python} ${./count.py} ${corpus} ${wordList} > $out
      '';
    };
in
{
  sv = language {
    code = "sv";
    listHash = "sha256-Vm0GFKVPPCQ7ykCXybuCTUYnWr/zFYIVfnPBZrcIlQA=";
    corpusHash = "sha256-+UXFbAl30sL7wJ/h80hNIpoIfWyack+rBbloVZ9luvk=";
  };
  en = language {
    code = "en";
    listHash = "sha256-U1H/QFsRJu9VV5HdTZeYpI4+mlAan8SBqdqVd1LPtFg=";
    corpusHash = "sha256-NgHiiE9ePC+HR1kD7FyNZxaETeZ2TOC0Cl1fSNmf7tA=";
    corpusBytes = 500000000;
  };
}
