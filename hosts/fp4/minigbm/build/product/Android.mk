# The test-suite projects that name these testcase directories are not in the
# tree. main.mk still files each suite's host libraries under them, and an
# empty one puts them under /lib, which Kati refuses to write.
$(foreach suite,vts tvts art-host-tests host-unit-tests,\
  $(eval COMPATIBILITY_TESTCASES_OUT_$(suite) ?= $(HOST_OUT)/$(suite)/android-$(suite)/testcases))
