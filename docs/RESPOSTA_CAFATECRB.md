# ScanParts → C.A.FATEC.R.B: respostas e o que já está pronto

Resposta ao `INTEGRACAO_SCANPARTS.md` (formato `fatec-chapa` v1.0).

## Já implementado (branch `pc-demo`)

A cada captura (tecla `s` na demo), o ScanParts grava `capturas/<data_hora>/peca_fatec.json`. O arquivo segue a seção 4 do contrato:

- tudo em mm, com origem no canto inferior esquerdo da chapa e Y para cima;
- a peça é posicionada a 10 mm da borda (chapa padrão 2000 × 1200);
- o contorno é fechado, sem repetir o primeiro ponto e sem pontos duplicados seguidos;
- arcos e furos viram polilinha com erro de corda ≤ 0,1 mm e segmentos ≤ 1 mm; as retas ficam só com as pontas;
- o arquivo é validado com shapely: um contorno com auto-interseção gera aviso, e um furo que encosta na borda ou se sobrepõe a outro é removido, também com aviso;
- os `avisos` registram:
  - "SEM ESCALA" quando a largura não foi informada;
  - que o contorno foi regularizado (simetria);
  - os furos achados só pela geometria;
  - os trechos que ficaram como polilinha da foto;
  - quando a peça não cabe na chapa;
- `job` = `SCAN-<data_hora>`, `nome` = `--nome`, `espessura` = `--espessura`.

Para testar do lado de vocês:
```
python -m plasma capturas/<data_hora>/peca_fatec.json --saida saida --svg
```

## Respostas da seção 8

1. **Como é o scan:** uma câmera de cima (IMX219, 8 MP, num Jetson Orin Nano) com IA. Um YOLO acha os furos, um YOLO-seg acha o contorno, e o resultado é regularizado (perspectiva corrigida pelos furos, simetria e diâmetros agrupados).
   - A escala vem da largura da peça medida com paquímetro (`--largura-mm`).
   - A precisão esperada fica em torno de ±0,3 a 0,5 mm para uma peça de cerca de 100 mm. Ainda falta validar com uma referência medida.
   - A meta de ±0,5 mm é viável. Abaixo disso precisa de calibração da câmera ou de uma régua ou padrão na imagem.
2. **Peça plana ou dobrada:** só peça **plana** (chapa cortada ou gabarito), vista de cima. Não faz planificação nem vê espessura (a espessura vem do parâmetro).
3. **Formatos exportados hoje:**
   - DXF, com retas, arcos e círculos de verdade;
   - PDF do desenho técnico;
   - STL;
   - script do Fusion 360;
   - e agora o JSON `fatec-chapa`.

   Se o leitor de DXF de vocês aceitar ARC e CIRCLE, o DXF também serve.
4. **Tipo de peça ou parâmetros do CAMduct:** não reconhece. O ScanParts mede a forma livre (contorno e furos); não sabe o que é uma redução, curva, colarinho ou plenum.
5. **Plataforma:** Python 3 (3.12 no Jetson, 3.10 ou mais no PC). Pode chamar `plasma` como biblioteca ou fazer HTTP (`POST /api/enviar`).

## Ainda não feito

- **Caso B (medido × esperado):** alinhar os dois `fatec-chapa` e devolver o desvio máximo por peça. O ScanParts já tem as funções para isso (`geometria.desvio_maximo`, alinhamento pelos eixos). Falta juntar.
- **Caso C:** enviar o `.nc` direto pelo `/api/enviar`.
- **Aninhamento:** hoje vai uma peça por chapa. Para várias peças, o aninhador fica do lado do C.A.FATEC.R.B.
