{
  buildPythonPackage,
  hatchling,
  plugd,
}:

buildPythonPackage {
  pname = "plugd-hello";
  inherit (plugd) version;
  pyproject = true;
  src = ./.;
  build-system = [ hatchling ];
  dependencies = [ plugd ];
  pythonImportsCheck = [ "plugd_hello" ];
  meta = {
    description = "Smallest plugd plugin, a template for new ones";
    inherit (plugd.meta) license platforms;
  };
}
