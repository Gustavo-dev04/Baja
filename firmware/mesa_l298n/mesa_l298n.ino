// ScanParts – mesa giratória: Arduino + ponte H L298N + motor de corrente contínua
//
// Baseado no código base da equipe (basecodeL298N_pulso): a mesa gira por impulsos.
// Esta versão aceita comandos do Jetson pela serial USB (115200 baud, um comando por linha):
//
//   G        um impulso (gira um passo); responde "OK <total de impulsos>" depois que a mesa parou
//   G 5      cinco impulsos seguidos
//   V 200    força do impulso (PWM, 0 a 255)
//   T 100    duração do impulso em ms (maior = gira mais)
//   P 2000   pausa entre impulsos no modo automático, em ms
//   D 0      sentido de rotação (0 = direita, 1 = esquerda)
//   A        liga o modo automático (gira sozinho, como o código base)
//   S        desliga o modo automático
//   ?        mostra os parâmetros
//
// Sem sensor de posição: o ângulo de cada impulso varia com o atrito e o peso da peça.
// O ângulo real de cada foto é medido pelos alvos do prato (24 marcas a cada 15°).

const int ENA = 9;   // PWM: força do motor
const int IN1 = 8;   // sentido de rotação
const int IN2 = 7;

const bool AUTOMATICO_AO_LIGAR = false;  // true = funciona sozinho, sem o Jetson (como o código base)
const unsigned long ASSENTAR_MS = 300;   // espera a mesa parar de balançar antes de responder "OK"

int velocidade = 200;              // força do impulso (0 a 255)
int tempoImpulso = 100;            // ms (maior = gira mais)
unsigned long tempoParado = 2000;  // ms parado entre os giros no modo automático (2 s)
int sentido = 0;                   // 0 = direita, 1 = esquerda

bool automatico = AUTOMATICO_AO_LIGAR;
unsigned long ultimoGiro = 0;
unsigned long impulsos = 0;
char linha[24];
byte tamanho = 0;

void aplicarSentido() {
  digitalWrite(IN1, sentido == 0 ? LOW : HIGH);
  digitalWrite(IN2, sentido == 0 ? HIGH : LOW);
}

void impulso() {
  analogWrite(ENA, velocidade);  // impulso
  delay(tempoImpulso);
  analogWrite(ENA, 0);           // para
  impulsos++;
}

void status() {
  Serial.print("STATUS V=");   Serial.print(velocidade);
  Serial.print(" T=");         Serial.print(tempoImpulso);
  Serial.print(" P=");         Serial.print(tempoParado);
  Serial.print(" D=");         Serial.print(sentido);
  Serial.print(" AUTO=");      Serial.print(automatico ? 1 : 0);
  Serial.print(" N=");         Serial.println(impulsos);
}

void executar(char *cmd) {
  char letra = toupper(cmd[0]);
  long valor = atol(cmd + 1);   // atol ignora os espaços antes do número
  bool temValor = false;
  for (char *c = cmd + 1; *c; c++) {
    if (isdigit(*c)) { temValor = true; break; }
  }

  switch (letra) {
    case 'G': {
      long n = temValor ? valor : 1;
      if (n < 1 || n > 500) { Serial.println("ERRO G 1..500"); return; }
      for (long i = 0; i < n; i++) {
        impulso();
        if (i < n - 1) delay(ASSENTAR_MS);
      }
      delay(ASSENTAR_MS);
      Serial.print("OK "); Serial.println(impulsos);
      return;
    }
    case 'V':
      if (!temValor || valor < 0 || valor > 255) { Serial.println("ERRO V 0..255"); return; }
      velocidade = valor; break;
    case 'T':
      if (!temValor || valor < 1 || valor > 2000) { Serial.println("ERRO T 1..2000"); return; }
      tempoImpulso = valor; break;
    case 'P':
      if (!temValor || valor < 0) { Serial.println("ERRO P >= 0"); return; }
      tempoParado = valor; break;
    case 'D':
      if (!temValor || (valor != 0 && valor != 1)) { Serial.println("ERRO D 0|1"); return; }
      sentido = valor; aplicarSentido(); break;
    case 'A':
      automatico = true; ultimoGiro = millis(); break;
    case 'S':
      automatico = false; break;
    case '?':
      status(); return;
    default:
      Serial.println("ERRO comando"); return;
  }
  Serial.println("OK");
}

void setup() {
  pinMode(ENA, OUTPUT);
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  aplicarSentido();        // gira para a direita
  analogWrite(ENA, 0);
  Serial.begin(115200);
  Serial.println("SCANPARTS MESA PRONTA");
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (tamanho > 0) {
        linha[tamanho] = '\0';
        executar(linha);
        tamanho = 0;
      }
    } else if (tamanho < sizeof(linha) - 1) {
      linha[tamanho++] = c;
    }
  }

  if (automatico && millis() - ultimoGiro >= tempoParado) {
    impulso();
    ultimoGiro = millis();
  }
}
