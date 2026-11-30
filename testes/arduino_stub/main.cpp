// Laço principal do Arduino: setup() uma vez e loop() para sempre.
void setup();
void loop();

int main() {
  setup();
  for (;;) {
    loop();
    delay(1);
  }
}
