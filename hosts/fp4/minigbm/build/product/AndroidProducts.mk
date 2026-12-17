# aosp_arm64 under another name: aosp_arm64.mk adds gsi_release.mk only for
# its own name, and that asks for VNDK snapshots 28 to 32 the tree lacks.
PRODUCT_MAKEFILES := $(LOCAL_DIR)/minigbm_arm64.mk
COMMON_LUNCH_CHOICES := minigbm_arm64-userdebug
