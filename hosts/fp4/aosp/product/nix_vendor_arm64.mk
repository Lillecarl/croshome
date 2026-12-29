$(call inherit-product, $(SRC_TARGET_DIR)/product/aosp_arm64.mk)
PRODUCT_NAME := nix_vendor_arm64
# Turns dexpreopt off: it needs ART's dex2oatd, which the tree lacks. Not
# WITH_DEXPREOPT: board_config.mk sets that after the product.
PRODUCT_USES_DEFAULT_ART_CONFIG := false
