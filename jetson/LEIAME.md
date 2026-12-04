# ScanParts no Jetson Orin Nano (IMX219 + TensorRT)

## Jetson recém-formatado

1. Grave o JetPack 7.2 (ou 6/5) no cartão/SSD pelo SDK Manager ou imagem de SD da NVIDIA e faça o primeiro boot (usuário, rede).
2. Ligue a câmera IMX219 no conector CSI 0 **com o Jetson desligado**.
3. No terminal do Jetson:

```bash
git clone -b pc-demo https://github.com/Gustavo-dev04/Baja.git ScanParts
cd ScanParts
bash jetson/instalar_jetson.sh
```

O script confere o JetPack, instala o que faltar (CUDA/TensorRT/OpenCV do JetPack, PyTorch para Jetson, Ultralytics),
cria o `.venv` enxergando o OpenCV **com GStreamer** do sistema (o do pip não abre a câmera CSI), testa a câmera e
converte os modelos para **TensorRT FP16** (uns minutos, só na 1ª vez; fica em `ia/modelos/*.engine`).

## Rodar a demo

```bash
bash jetson/turbo.sh      # modo de energia máximo + clocks no máximo (a cada boot)
bash jetson/demo.sh       # IMX219 ao vivo, TensorRT
```

Teclas iguais às do PC: `s` gera a peça, `f` tela cheia, `q` sai.

## O que foi otimizado para o Jetson

- **Câmera:** o sensor continua capturando em 3280×2464, mas o hardware do Jetson (nvvidconv) entrega 1640×1232 para o
  programa: mesmo campo de visão, 4× menos pixels para a CPU. `appsink drop=1 max-buffers=1`: sempre o quadro mais novo.
  `--csi-saida 1280x960` deixa ainda mais leve.
- **Cor:** a IMX219 grande-angular sai roxa; a correção (`corrigir_cor`) roda a cada 1,5 s numa miniatura e vira uma
  tabela (LUT) aplicada em cada quadro (~4 ms).
- **IA:** TensorRT FP16 nos 4 modelos (furos 640 e 1280, forma 640, FastSAM 1024).
- **Backend automático:** `--backend auto` (padrão) escolhe TensorRT no Jetson e OpenVINO no PC.

## Problemas comuns

| Sintoma | Solução |
|---|---|
| `Não abriu a fonte 'csi'` | `sudo systemctl restart nvargus-daemon`; confira o cabo (contatos virados para o lado certo); `gst-launch-1.0 nvarguscamerasrc ! fakesink` |
| Câmera abre no gst-launch mas não no Python | o `cv2` do pip entrou no venv: `pip uninstall -y opencv-python` (o script já faz isso) |
| `torch` sem CUDA | rode `bash jetson/instalar_jetson.sh` de novo (reinstala o wheel da NVIDIA) |
| TensorRT falhou ao converter | a demo roda com `bash jetson/demo.sh --backend torch` (mais lenta) |
| Imagem roxa | normal sem a correção; ela entra sozinha em ~2 s |

## Jetson travou ao abrir a demo depois de um `git pull`?
Quando um modelo muda, ele precisa ser convertido para TensorRT de novo. Isso agora roda **antes** da demo,
sozinho (`jetson/preparar_modelos.sh`, chamado pelo `demo.sh`), com a câmera parada e um swap de 4 GB criado na
1ª vez (pede a senha). Leva alguns minutos: não mexa no Jetson até a demo abrir.
