# dynhetz as a "Dynamist machine": a SPIRE agent of sg1's trust domain.
# Processes here get SPIFFE identities from the Workload API at
# /run/spire/agent/public/api.sock; sg1's ClusterStaticEntry objects say
# which (solid-kubernetes environments/sg1/kubernetes/spire.nix).
#
# The machine joins with the key and certificate it made for itself in
# /var/lib/spire-machine. sg1 lists the certificate; the module's README
# (solid-kubernetes components/spire) says how to replace it.
{ inputs, ... }:
{
  imports = [ (inputs.solid-kubernetes.outPath + "/components/spire/machine.nix") ];

  services.spire-machine = {
    enable = true;
    trustDomain = "sg1.dynamist.cloud";
  };
}
