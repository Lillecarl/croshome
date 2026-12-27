# Sweden's Country Signing CAs, from Polisen. The SHA-1 of each file
# matches Polisen's list, served over HTTPS:
# https://polisen.se/b95ba4cf1c243de541deb537979aabc9/contentassets/359ae9679d4949cc869baaf6733fb29c/swedish-csca-information-en.pdf
# The download itself is plain HTTP, so these hashes are the trust anchor.
{ linkFarm, fetchurl }:
let
  csca = name: hash: {
    name = "${name}.der";
    path = fetchurl {
      url = "http://cert.polisen.se/CSCA/${name}.der";
      inherit hash;
    };
  };
in
linkFarm "se-cscas" [
  # 2018; SHA-1 9a7eae6e140483ad9a33cdd8692e6b73c1d378d8
  (csca "SE_CSCA_049C29FD89AC0C51" "sha256-HfThGd+w3sXjxQoGaZvamgLvGfma7fyV3uajml30nCs=")
  # 2021; SHA-1 238f079f76c9853fdbd3e22100a27e06a9be84c8
  (csca "SE_CSCA_2B668C26D743C495" "sha256-DKPJAHAtuvi4rduuh8c1yCu2g2z9990n/IJl81qzl/8=")
  # 2024; SHA-1 f7fd7b82d07b369f9732a636d727152ceb427fdb
  (csca "SE_CSCA_0737FED492F1EDB7" "sha256-NTvThju1JqP4oKNureCDZezLoD/xOl96yPrFOafbF/8=")
]
