{ mobile-nixos }:
{ lib, pkgs, ... }:

let
  # The device port's kernel, with the patches only this phone carries.
  # They go after the device's own; the patched tree is identical to the
  # one with each patch at its number (checked 2026-12-20).
  kernel = (pkgs.callPackage "${mobile-nixos}/devices/fairphone-fp4/kernel" { }).overrideAttrs (old: {
    patches = old.patches ++ [
      # Call audio, kept here until it is tuned (feedback howl, poor voice
      # in the first calls): sc7280-mainline/linux PR #35 (the FP5's
      # q6voice drivers, merged 2026-09-18), without its FP5/kodiak DT,
      # aw88261, defconfig and q6core topology commits; the device's 0031
      # already registers the topologies, under the same function name.
      ./kernel/0039-ASoC-qdsp6-q6voice-call-audio-from-sc7280-mainline.patch
      ./kernel/0040-arm64-dts-qcom-sm6350-fp4-add-q6voice-nodes.patch
      # /dev/nciN for Android's NFC stack under Waydroid. From
      # patrickjquinn/Marathon-Shell (linux-zinwa-q25 0185); not sent
      # upstream as of 2026-12-19.
      ./kernel/0042-nfc-nci-add-a-raw-device-for-userspace-NCI-stacks.patch
    ];
  });
in
{
  mobile.boot.stage-1.kernel.package = lib.mkForce kernel;

  # Strict mode (common-configuration's default) only validates structured
  # config against the device's config file; these options must be merged
  # into it.
  mobile.boot.stage-1.kernel.useStrictKernelConfig = false;

  mobile.kernel.structuredConfig = [
    # Boot-time GLINK traces (trace_event=qcom_glink:*) and return-value
    # probes.
    (helpers: with helpers; {
      FTRACE = yes;
      KPROBE_EVENTS = yes;
      UPROBE_EVENTS = yes;
    })
    # imsd runs SIP over an ESP transport-mode association to the P-CSCF,
    # set up through XFRM.
    (helpers: with helpers; {
      INET_ESP = module;
      INET6_ESP = module;
    })
    # From the q6voice patch above, so the device's config file lacks it.
    (helpers: with helpers; {
      SND_SOC_QDSP6_Q6VOICE = module;
    })
  ];
}
