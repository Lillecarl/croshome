// libbase's GetProperty on the NDK's system property call.
#pragma once

#include <sys/system_properties.h>

#include <string>

namespace android::base {

inline std::string GetProperty(const std::string& key, const std::string& default_value) {
  char value[PROP_VALUE_MAX] = {};
  return __system_property_get(key.c_str(), value) > 0 ? std::string(value) : default_value;
}

}  // namespace android::base
