// Arduino "de mentira" para rodar o firmware no PC (teste sem a placa).
// Serial = stdin/stdout; analogWrite/digitalWrite vão para o stderr como log.
#pragma once
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <thread>
#include <poll.h>
#include <unistd.h>

typedef unsigned char byte;
#define LOW 0
#define HIGH 1
#define OUTPUT 1

inline unsigned long millis() {
  static auto t0 = std::chrono::steady_clock::now();
  return (unsigned long)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
}
inline void delay(unsigned long ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }
inline void pinMode(int, int) {}
inline void digitalWrite(int pino, int v) { std::fprintf(stderr, "digitalWrite %d %d\n", pino, v); }
inline void analogWrite(int pino, int v) { std::fprintf(stderr, "analogWrite %d %d t=%lu\n", pino, v, millis()); }

struct SerialFalso {
  void begin(long) {}
  int available() {
    pollfd p{0, POLLIN, 0};
    return poll(&p, 1, 0) > 0 && (p.revents & POLLIN) ? 1 : 0;
  }
  int read() {
    unsigned char c;
    return ::read(0, &c, 1) == 1 ? c : -1;
  }
  void w(const char *s) { if (::write(1, s, std::strlen(s)) < 0) {} }
  void print(const char *s) { w(s); }
  void print(long v) { char b[24]; std::snprintf(b, sizeof b, "%ld", v); w(b); }
  void print(unsigned long v) { char b[24]; std::snprintf(b, sizeof b, "%lu", v); w(b); }
  void print(int v) { print((long)v); }
  template <typename T> void println(T v) { print(v); w("\r\n"); }
  void println() { w("\r\n"); }
};
inline SerialFalso Serial;
