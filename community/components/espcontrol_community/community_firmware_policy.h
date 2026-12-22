#pragma once
#ifndef ESPCONTROL_COMMUNITY_FIRMWARE_POLICY_H
#define ESPCONTROL_COMMUNITY_FIRMWARE_POLICY_H

// Community firmware update policy: extends upstream's newer-only install check
// to community version tags such as v0.21.0-upstream.v2.19.3 and
// v0.21.0-upstream.v2.19.3-preview.1. Force-included by espcontrol_community.
#if defined(__cplusplus) && defined(__has_include)
#if __has_include("esphome/components/espcontrol/device_ui_limits.h")
#include <array>
#include <charconv>
#include <cstdint>
#include <string_view>

namespace espcontrol_community {

struct ReleaseVersion {
  std::array<unsigned, 3> version{};
  std::array<unsigned, 3> upstream{};
  bool has_upstream{false};
  bool prerelease{false};
  uint64_t sequence{0};
};

inline bool parse_release_version(std::string_view text, ReleaseVersion &release) {
  release = {};
  if (text.substr(0, 1) != "v") return false;
  text.remove_prefix(1);
  const auto read_number = [&text](auto &number) -> bool {
    if (text.empty()) return false;
    const auto result = std::from_chars(text.data(), text.data() + text.size(), number);
    if (result.ec != std::errc{}) return false;
    text.remove_prefix(result.ptr - text.data());
    return true;
  };
  for (unsigned i = 0; i < release.version.size(); ++i) {
    if (i != 0) {
      if (text.substr(0, 1) != ".") return false;
      text.remove_prefix(1);
    }
    if (!read_number(release.version[i])) return false;
  }
  if (text.empty()) return true;

  constexpr std::string_view upstream_prefix = "-upstream.v";
  if (text.substr(0, upstream_prefix.size()) == upstream_prefix) {
    text.remove_prefix(upstream_prefix.size());
    release.has_upstream = true;
    for (unsigned i = 0; i < release.upstream.size(); ++i) {
      if (i != 0) {
        if (text.substr(0, 1) != ".") return false;
        text.remove_prefix(1);
      }
      if (!read_number(release.upstream[i])) return false;
    }
    if (text.empty()) return true;
    constexpr std::string_view preview_prefix = "-preview.";
    if (text.substr(0, preview_prefix.size()) != preview_prefix) return false;
    text.remove_prefix(preview_prefix.size());
    release.prerelease = true;
    return read_number(release.sequence) && text.empty();
  }

  constexpr std::string_view beta_prefix = "-beta.";
  constexpr std::string_view nightly_prefix = "-nightly.";
  if (text.substr(0, beta_prefix.size()) == beta_prefix) text.remove_prefix(beta_prefix.size());
  else if (text.substr(0, nightly_prefix.size()) == nightly_prefix) text.remove_prefix(nightly_prefix.size());
  else return false;
  release.prerelease = true;
  return read_number(release.sequence) && text.empty();
}

inline bool is_upgrade(std::string_view current, std::string_view target) {
  ReleaseVersion from;
  ReleaseVersion to;
  if (!parse_release_version(current, from) || !parse_release_version(target, to))
    return false;
  if (from.has_upstream != to.has_upstream) return false;
  if (from.version != to.version) return to.version > from.version;
  if (from.has_upstream && from.upstream != to.upstream) return to.upstream > from.upstream;
  if (from.prerelease != to.prerelease) return from.prerelease;
  return from.prerelease && to.sequence > from.sequence;
}

inline bool can_install_release(std::string_view current, std::string_view target, bool manual) {
  if (manual && (current == "dev" || current.substr(0, 4) == "dev-")) {
    ReleaseVersion release;
    return parse_release_version(target, release);
  }
  return is_upgrade(current, target);
}

}  // namespace espcontrol_community
#endif
#endif
#endif  // ESPCONTROL_COMMUNITY_FIRMWARE_POLICY_H
