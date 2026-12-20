# shitbox's part of its domicile desktop: ../../../home/linux/domicile is the
# rest. greetd's domicile login screen starts it (../domicile.nix).
{
  imports = [ ../../../home/linux/domicile ];

  xdg.configFile."domicile/shell.js".source = ./domicile/shell.js;

  domicile.settings = {
    # The Huawei comes first, so it is primary. The BenQ stands right of it,
    # turned a quarter clockwise, so its content turns back: rotate-90.
    # Measured with a ruler page: the Huawei's 1440 px span about 1250 BenQ
    # px, from BenQ y ≈ 282 (250 read + 32 px bar). Scale 0.87 makes a logical
    # pixel the same physical size on both, so the pointer crosses level
    # along the whole edge; 282 / 0.87 ≈ 324 puts the BenQ that far above.
    output.profiles = [
      {
        name = "desk";
        displays = [
          {
            display = "HWV XWU-CBA";
            position = [
              0
              0
            ];
          }
          {
            display = "BNQ BenQ XL2430T Y9F00496SL0";
            position = [
              2560
              (-324)
            ];
            scale = 0.87;
            refresh = 144;
            transform = "rotate-90";
          }
        ];
      }
    ];
    # A playing video or another inhibitor holds both off.
    idle = {
      lock_after_seconds = 600;
      blank_after_seconds = 1800;
      # The mouse moves by itself.
      ignore_pointer_motion = true;
    };
    extensions.unpacked = [
      # Vim scrolling and link hints, from its checkout.
      "~/Code/domicile-svelte/extensions/pagekeys"
    ];
  };
}
