#pragma once

#include <Arduino.h>

// Declared in a header so Arduino's sketch preprocessor knows this type before
// it auto-generates function prototypes for the .ino file.
struct Sha256Context {
  uint32_t state[8];
  uint64_t processedBits;
  uint8_t block[64];
  size_t blockLength;
};
