# ScanParts no notebook (Windows + Intel i3-1315U + OpenVINO)

O Jetson ficou indisponível. Esta branch (`pc-demo`) roda a demonstração no notebook usando **OpenVINO**: nada de CUDA ou TensorRT. O código do Jetson continua igual e pode ser escolhido por opção (`--backend torch|tensorrt`, `--source csi`).

**O que a demo faz:**
- **Ao vivo**, a câmera mostra a peça com:
  - os **furos** que a nossa IA (YOLO11n) encontra, com rastreamento entre quadros para a contagem não piscar;
  - a **forma** da peça (contorno pelo FastSAM, recalculado em segundo plano a cada ~1 s).
- Na tecla **`s`**, gera a **peça** em `capturas/<data_hora>/`:
  - desenho técnico A4 em 1º diedro (PDF/PNG);
  - DXF;
  - **peça 3D (STL)**;
  - script do Fusion.
- Com o **add-in** instalado (seção 4b), o **Fusion cria a peça sozinho**: esboço, furos e extrusão num design novo.

## 1. Preparar o notebook (uma vez)

- **Energia:** notebook **na tomada** e Windows em **"Melhor desempenho"** (Configurações → Sistema → Energia).
- **Python:** **3.11** (python.org). Na instalação, marque *Add python.exe to PATH*.
- **Driver de vídeo:** atualize o driver gráfico da Intel (Intel Driver & Support Assistant), para o OpenVINO enxergar a GPU integrada.

## 2. Instalar

No PowerShell ou Prompt, dentro da pasta do projeto:

```bat
git clone -b pc-demo <url-do-repositorio> Baja
```

```bat
cd Baja
```

```bat
py -3.11 -m venv .venv
```

```bat
.venv\Scripts\activate
```

```bat
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
```

```bat
pip install -r requirements-pc.txt
```

Conferir se o OpenVINO enxerga a GPU:

```bat
python -c "import openvino as ov; print(ov.Core().available_devices)"
```

O certo é aparecer `['CPU', 'GPU']`. Se aparecer só `['CPU']`, atualize o driver Intel. A demo roda na CPU do mesmo jeito.

## 3. Converter os modelos (uma vez, automático)

Na primeira execução, o programa converte sozinho os pesos para **OpenVINO IR**, sem retreinar nem alterar os pesos:

| Modelo | Uso | Conversão |
|---|---|---|
| `ia/modelos/furos_v1.pt` (YOLO11n da equipe) | furos ao vivo (640) e no desenho (640 + 1280) | FP16, entrada fixa |
| `ia/modelos/FastSAM-s.pt` | contorno da peça no desenho (1024) | FP32, entrada dinâmica (contorno igual ao do PyTorch) |

As pastas `ia/modelos/*_openvino_model/` e o cache de compilação `ov_cache/` são criados na hora e não vão para o git. Com o cache, **da segunda vez em diante a demo abre em poucos segundos**.

Para converter antes, sem abrir a câmera:

```bat
python benchmark_pc.py --n 20
```

## 4. Rodar a demo

Duplo clique em **`run_demo.bat`**, ou:

```bat
python demo.py --source 0 --backend openvino --device AUTO
```

**Teclas:**
- **`s`:** gera a peça (desenho PDF + DXF + STL + script do Fusion), abre o desenho, abre o Fusion se estiver fechado e avisa o add-in. `--sem-abrir` desliga a abertura automática;
- **`f`:** liga ou desliga a tela cheia;
- **`q`** ou **Esc:** sai.

**Opções de `--source`:**
- `0`, `1`, …: webcam. No Windows usa DirectShow, MJPG e 1280×720.
- `video.mp4`: um vídeo.
- `demo_imagens`: pasta de fotos.
- `csi`: a IMX219 no Jetson.

**Dicas de foto:** peça **inteira** no quadro, com sobra de fundo em volta. Se encostar na borda, a tela mostra *"peca cortada - afaste a camera"* e o desenho não é gerado. Fundo liso e claro (folha sulfite) dá a melhor forma. Brilhos, riscos, caixas "vazias" (sem contraste) e caixas na borda da peça (canto escuro, parede lateral: sem metal em volta) são descartados como falso furo. A **sombra** e a parede lateral escura coladas na peça são tiradas da forma automaticamente. Mesmo assim, luz **de cima** (luminária ou lanterna do celular na vertical) dá a forma mais limpa.

**Estabilidade (padrão):**
- **Forma (modelo treinado):** `ia/modelos/forma_v1.pt` é um YOLO11n-seg (classe `peca`) treinado com as fotos da peça tiradas pelo `coletar.py`, já sem a sombra. É a 1ª opção ao vivo e na tecla `s`, com OpenVINO (~60 ms no CPU). Se ele deixar furos de fora ou não achar a peça, entram os métodos abaixo. `--sem-forma-ia` desliga.
- **Forma (reserva):** com fundo liso (folha sulfite), a forma vem de uma segmentação clássica. O fundo é medido pela borda da imagem, e a peça é o que difere dele em cor ou textura. É bem mais estável que o FastSAM nesse cenário e não roda rede. Com fundo variado, ou se ela falhar, entra o FastSAM.
- **Vários quadros:** a tecla `s` junta **5 quadros** do último 1,5 s. Só entra furo que aparece na maioria deles, e a forma sai de uma votação. Furo falso que pisca em um quadro não entra. `--quadros 1` volta a usar só o quadro atual.
- **Duplicatas:** caixa com mais da metade dentro de outra é descartada.

**Desenho regularizado (padrão):** a foto tem perspectiva e sombra, então os furos de mesmo tamanho saem com diâmetros diferentes e a forma sai torta. Na tecla `s`, o programa:
- **corrige a perspectiva** (celular inclinado) pelos furos: se o padrão de furos é quase simétrico, acha a homografia que o deixa simétrico e aplica na forma também;
- detecta a **simetria** da peça (1 ou 2 eixos, giro de 180° ou 90°) pelos furos **e** pela forma;
- se ela existir, tira a média entre as partes iguais (mediana da distância à borda: contorno liso, defeito de uma cópia some). Se a forma também tem giro de 90° (quadrado com 4 arcos iguais), a forma usa as 8 cópias;
- o contorno vira **retas e arcos de qualquer raio** (perfil fechado no DXF/Fusion), não mais polilinha;
- **agrupa os diâmetros** parecidos (ex.: 10× Ø9,3 e 6× Ø6,7).

A nota 5 do desenho diz o que foi aplicado. Peça sem simetria só tem os diâmetros agrupados, e só quando os grupos são claros. Para o desenho fiel à foto, use `--sem-regularizar`.

**Retreinar a forma com mais fotos:** `python coletar.py --source <câmera>` salva fotos limpas em `dados_forma/` (ESPAÇO = foto, `a` = automático). Gire e mude a peça de lugar, com e sem luz extra, sem a mão no quadro. Os rótulos (contorno da peça) e o treino foram feitos fora do repositório; o peso final fica em `ia/modelos/forma_v1.pt`. Versão atual: celular + fotos "disfarçadas" de câmera do Jetson (cor, desfoque, ruído, vinheta) + fotos reais da IMX219 com rótulo automático conferido. Nas fotos do Jetson que ficaram fora do treino: 16/16 furos em 51 de 54 (antes 30), simetria achada em todas e o desenho sai igual entre fotos (IoU 0,96; antes 0,90). Versão 4: também treinada com a engrenagem e a estrela (fotos da IMX219, rótulos pelo FastSAM com caixa, conferidos). Em fotos fora do treino, IoU da máscara: engrenagem 0,78 -> 0,98, estrela 0,73 -> 0,96; cruz com 16/16 furos em todas e desenho mais consistente (0,956 -> 0,981). Peça nova: `bash jetson/coletar.sh NOME` + `bash jetson/enviar_fotos.sh` e retreinar do mesmo jeito.

**Fallback:** se a webcam falhar, a demo **cai sozinha** para `demo_imagens/` (fotos reais da peça) e avisa no terminal.

**Outras opções:**
- `--device GPU|CPU|AUTO`;
- `--imgsz 640`: entrada do modelo; a captura não muda;
- `--nome "Flange em X"`, `--espessura 3`, `--largura-mm 98`: usados no desenho.

Também dá para gerar o desenho de uma foto, sem a demo:

```bat
python -m scanparts desenhar demo_imagens\01_flange_fundo_escuro.jpg --saida desenho --backend openvino --device GPU
```

## 4b. Fusion abrindo a peça sozinho (add-in)

Rode uma vez:

```bat
python instalar_fusion.py
```

Abra ou reinicie o **Fusion** e confira se o **ScanParts** aparece rodando em *Utilitários → Scripts e suplementos → aba Suplementos*. Se não aparecer, selecione-o e clique em **Executar**, marcando *Executar na inicialização*.

Daí em diante, com o Fusion aberto, cada **`s`** na demo cria um design novo com a peça.

**Plano B, sem add-in:** em *Utilitários → Scripts e suplementos → +*, escolha o `capturas\<data_hora>\peca_fusion.py` e clique em **Executar** (antes, abra um design novo).

## 5. FPS medido

No notebook, rode `python benchmark_pc.py`. Ele mede CPU, GPU e AUTO e **substitui a tabela abaixo**. Por enquanto, os valores são de referência e foram medidos no servidor de testes (Linux, Xeon com 4 threads, sem GPU Intel), não no i3.

<!-- FPS_INICIO -->
**Medido no notebook da demo (Intel Core i3-1315U, Windows 11, GPU Intel UHD), 03/12/2026:**

| Backend | Dispositivo | Precisão | FPS ao vivo (YOLO 640) | Abrir + aquecer | Gerar a peça (desenho) |
|---|---|---|---|---|---|
| torch | CPU | FP32 (torch) | 10,8 | 43,9 s | 2,4 s |
| openvino | CPU | FP16 | 10,4 | 5,9 s | 11,7 s |
| openvino | GPU | FP16 | **54,0** | 21,5 s | 75,2 s |
| openvino | **AUTO** | FP16 | **49,9** | **0,4 s** | **1,8 s** |

**Use `--device AUTO` na apresentação.** O vídeo ao vivo roda na GPU (~50 FPS) e a geração da peça não trava. Em `GPU` puro, o FastSAM (entrada de tamanho variável) recompila na GPU e a primeira peça demora mais de 1 minuto. Os tempos de "abrir" já contam com o cache `ov_cache/`. Na primeira execução da máquina, compilar tudo leva mais.
<!-- FPS_FIM -->

**INT8 (NNCF):** só vale a pena se o FP16 ficar abaixo de ~5 FPS. No servidor de testes, o FP16 na CPU deu mais de 40 FPS, então não foi necessário. Também não há dados reais rotulados para calibrar a quantização sem mudar a precisão.

## 6. Validação (OpenVINO × PyTorch)

| Teste | Resultado |
|---|---|
| Detecção de furos em 10 imagens (4 fotos reais + 6 sintéticas), conf. 0,35 | Mesmo número de furos; **pior IoU 0,952**; maior diferença de confiança 0,09 |
| Desenho técnico, 3 imagens (`demo_imagens/`) | Mesmos furos (14, 17 e 4); dimensões com diferença ≤ 0,2 %; posição dos furos com diferença ≤ 0,47 (escala de 100) |
| Estabilidade: 10 min seguidos (`demo.py --teste-estabilidade 600`, inferência contínua + 1 desenho por minuto) | 18.159 quadros, FPS estável (29,7–30,6), 9 desenhos, memória estabilizada em 1,46–1,55 GB, sem crescer, sem travar |
| Janela real da demo (display virtual, teclas simuladas `s`, `f`, `q`) | Fallback da webcam para `demo_imagens/` OK; furos estáveis e "Forma: OK" ao vivo; peça gerada (PDF, DXF, STL estanque, script do Fusion que compila); saída limpa |
| Rastreador com a IA "piscando" (cada furo em só 70% dos quadros, falsos esporádicos) | Contagem bruta trocou de valor 224 vezes (3 a 10); rastreada, **1 vez** (10 a 11) |

## 7. O que mudou e o que é de cada plataforma

| Arquivo | Mudança |
|---|---|
| `scanparts/infer.py` (novo) | Backend `torch` / `openvino` / `tensorrt` e device `GPU`/`CPU`/`AUTO`. Faz a conversão para OpenVINO, liga o `CACHE_DIR`, faz o warmup e cuida dos nomes de dispositivo do Ultralytics (`xpu`, ou `intel:gpu` nas versões antigas) |
| `scanparts/camera.py` (novo) | Fonte `csi` / webcam / vídeo / pasta; captura em thread com fila de tamanho 1 |
| `demo.py` (novo) | Tela cheia, FPS, **furos estáveis** (rastreador: confirma com 3 quadros, apaga após 10 faltas), **forma ao vivo** (FastSAM em thread), tecla `s` gerando PDF, DXF, STL e Fusion, fallback automático e `--teste-estabilidade` |
| `fusion_addin/ScanParts` + `instalar_fusion.py` (novos) | Add-in que vigia `capturas/ultimo.json` e cria a peça no Fusion |
| `scanparts/regularizar.py` (novo) | Simetria + diâmetros agrupados no desenho (`--sem-regularizar` desliga) |
| `scanparts/desenho.py` | `exportar_stl` (peça 3D) e polilinha do contorno fechada (o Fusion acha o perfil) |
| `scanparts/desenho.py` | Os modelos passam a ser carregados pelo `infer` (lógica e limiares iguais) |
| `scanparts/mesa.py` | Porta serial também no Windows (COMx) |
| `scanparts/__main__.py` | `desenhar` ganhou `--backend` e `--device` |
| `benchmark_pc.py`, `run_demo.bat`, `requirements-pc.txt` | Novos |

**Só do Jetson (intocado):** `scanparts/captura.py` (GStreamer `nvarguscamerasrc`), `--source csi` e `--backend torch` com CUDA automático.

**Só do PC:** OpenVINO, DirectShow e `run_demo.bat`.
