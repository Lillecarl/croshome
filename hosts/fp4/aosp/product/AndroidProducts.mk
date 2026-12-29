# AOSP's products under another name: aosp_arm64.mk adds gsi_release.mk only for
# its own name, and that asks for VNDK snapshots 28 to 32 the tree lacks.
PRODUCT_MAKEFILES := $(LOCAL_DIR)/nix_vendor_arm64.mk $(LOCAL_DIR)/nix_vendor_x86_64.mk
COMMON_LUNCH_CHOICES := nix_vendor_arm64-userdebug nix_vendor_x86_64-userdebug
