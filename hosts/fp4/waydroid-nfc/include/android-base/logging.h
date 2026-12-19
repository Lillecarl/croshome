// The part of libbase's logging that the HAL uses, on liblog alone: libbase
// is no NDK library, and the vendor image Waydroid ships may lack it.
#pragma once

#include <android/log.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <sstream>

namespace android::base {

enum LogSeverity {
  VERBOSE = ANDROID_LOG_VERBOSE,
  DEBUG = ANDROID_LOG_DEBUG,
  INFO = ANDROID_LOG_INFO,
  WARNING = ANDROID_LOG_WARN,
  ERROR = ANDROID_LOG_ERROR,
  FATAL = ANDROID_LOG_FATAL,
};

class LogMessage {
 public:
  LogMessage(LogSeverity severity, int error) : severity_(severity), error_(error) {}
  ~LogMessage() {
    if (error_ >= 0) stream_ << ": " << strerror(error_);
    __android_log_write(severity_, LOG_TAG, stream_.str().c_str());
    if (severity_ == FATAL) abort();
  }
  std::ostream& stream() { return stream_; }

 private:
  LogSeverity severity_;
  int error_;
  std::ostringstream stream_;
};

}  // namespace android::base

#define LOG(severity) ::android::base::LogMessage(::android::base::severity, -1).stream()
#define PLOG(severity) ::android::base::LogMessage(::android::base::severity, errno).stream()
#define CHECK_EQ(a, b) \
  if ((a) != (b)) LOG(FATAL) << "Check failed: " #a " == " #b " "
