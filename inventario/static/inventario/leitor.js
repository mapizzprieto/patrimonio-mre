/* Leitura de código de barras pela câmera, comum às telas de coleta.
   Usa o leitor nativo do navegador (BarcodeDetector) quando existe; senão o zxing-cpp em WebAssembly,
   servido pelo próprio sistema (sem CDN) e carregado só quando necessário.
   As etiquetas de patrimônio do MRE são Code 128 e contêm só o número (às vezes com zeros à esquerda). */
(function(){
  "use strict";
  window.LeitorCamera = function(opts){
    // opts: {video, status, formatos: ["code_128", ...], zxing: {js, wasm}, aoLer: fn(numero)}
    const formatos = opts.formatos || ["code_128"];
    let parar = null, ultimo = "", quando = 0, pausado = false, audio = null;
    const ignorado = {n: "", ate: 0};   // número recém-registrado: a etiqueta ainda pode estar na frente da câmera

    function bip(){   // aviso sonoro curto; o AudioContext é criado no toque em "Câmera" (exigência do iPhone)
      try {
        if (!audio) return;
        const o = audio.createOscillator(), g = audio.createGain();
        o.frequency.value = 1800; g.gain.value = 0.15;
        o.connect(g); g.connect(audio.destination);
        o.start(); o.stop(audio.currentTime + 0.12);
      } catch (e) {}
      if (navigator.vibrate) navigator.vibrate(80);
    }

    function congelar(){ pausado = true; try { opts.video.pause(); } catch (e) {} }
    function retomar(){ pausado = false; if (parar) { try { opts.video.play(); } catch (e) {} } }

    function codigo(txt){
      const n = (txt || "").replace(/\D/g, "").replace(/^0+(?=\d)/, "");
      if (!n || pausado) return;
      const agora = Date.now();
      if (n === ignorado.n && agora < ignorado.ate) return;
      if (n === ultimo && agora - quando < 3000) return;   // a mesma etiqueta continua na frente da câmera
      ultimo = n; quando = agora;
      if (opts.congelarAoLer !== false) congelar();          // imagem parada até a leitura ser confirmada
      bip();
      opts.aoLer(n);
    }

    async function abrir(){
      if (parar) return;
      try { audio = audio || new (window.AudioContext || window.webkitAudioContext)(); audio.resume(); } catch (e) {}
      pausado = false;
      const video = opts.video;
      try {
        if ("BarcodeDetector" in window){
          const suportados = await BarcodeDetector.getSupportedFormats();
          const usar = formatos.filter(f => suportados.includes(f));
          if (usar.length){
            const det = new BarcodeDetector({formats: usar});
            const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
            video.srcObject = stream; await video.play();
            let ativo = true;
            const laco = async () => {
              if (!ativo) return;
              try { const c = await det.detect(video); if (c.length) codigo(c[0].rawValue); } catch (e) {}
              setTimeout(laco, 200);
            };
            laco();
            parar = () => { ativo = false; stream.getTracks().forEach(t => t.stop()); video.srcObject = null; };
            if (opts.status) opts.status.textContent = "Aponte para o código de barras.";
            return;
          }
        }
        // Alternativa (iPhone/Safari e navegadores sem leitor nativo): zxing-cpp compilado para WebAssembly.
        if (!window.ZXingWASM){
          await new Promise((ok, falha) => {
            const s = document.createElement("script"); s.src = opts.zxing.js; s.onload = ok; s.onerror = falha;
            document.head.appendChild(s);
          });
          ZXingWASM.prepareZXingModule({overrides: {locateFile: (arq, pref) => arq.endsWith(".wasm") ? opts.zxing.wasm : pref + arq},
                                       fireImmediately: true});
        }
        const NOMES = {code_128: "Code128", code_39: "Code39", code_93: "Code93", codabar: "Codabar", ean_13: "EAN13",
                       ean_8: "EAN8", itf: "ITF", upc_a: "UPCA", upc_e: "UPCE"};
        const opcoes = {formats: formatos.map(f => NOMES[f]).filter(Boolean), tryHarder: true, maxNumberOfSymbols: 1};
        const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment", width: {ideal: 1280}}});
        video.srcObject = stream; await video.play();
        const tela = document.createElement("canvas"), ctx = tela.getContext("2d", {willReadFrequently: true});
        let ativo = true;
        const laco = async () => {
          if (!ativo) return;
          try {
            if (video.videoWidth){
              const esc = Math.min(1, 1280 / video.videoWidth);
              tela.width = video.videoWidth * esc; tela.height = video.videoHeight * esc;
              ctx.drawImage(video, 0, 0, tela.width, tela.height);
              const r = await ZXingWASM.readBarcodes(ctx.getImageData(0, 0, tela.width, tela.height), opcoes);
              if (r.length && r[0].isValid) codigo(r[0].text);
            }
          } catch (e) {}
          setTimeout(laco, 250);
        };
        laco();
        parar = () => { ativo = false; stream.getTracks().forEach(t => t.stop()); video.srcObject = null; };
        if (opts.status) opts.status.textContent = "Aponte para o código de barras.";
      } catch (e) {
        parar = null;
        if (opts.status) opts.status.textContent = "Não foi possível usar a câmera: " + (e.message || e);
      }
    }

    return {
      abrir,
      fechar(){ if (parar) parar(); parar = null; },
      pausar(p){ if (p) congelar(); else retomar(); },
      congelar, retomar,
      ignorar(n, ms){ ignorado.n = String(n).replace(/^0+(?=\d)/, ""); ignorado.ate = Date.now() + (ms || 20000); },
      ativa(){ return !!parar; },
    };
  };
})();
