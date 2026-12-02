/* Escolha de local em três etapas: prédio → andar → sala.
   Aplica-se a <select class="local3"> cujas opções têm data-p (prédio), data-a (andar) e data-s (sala).
   O select original fica escondido e continua sendo o campo enviado.
   Com data-novo-form="id", permite criar sala (e prédio/andar) nova: preenche e envia o formulário indicado
   (campos predio, andar, sala). */
(function(){
  "use strict";
  const NOVO = "__novo__";
  function el(tag, props){ return Object.assign(document.createElement(tag), props || {}); }
  function encher(sel, valores, vazio, novo){
    sel.innerHTML = "";
    if (vazio !== null) sel.add(new Option(vazio, ""));
    valores.forEach(([v, t]) => sel.add(new Option(t, v)));
    if (novo) sel.add(new Option(novo, NOVO));
  }
  function unicos(lista){ return [...new Set(lista)]; }

  function montar(orig){
    const itens = [...orig.options].filter(o => o.value).map(o => ({pk: o.value, p: o.dataset.p || "", a: o.dataset.a || "", s: o.dataset.s || o.textContent}));
    const formNovo = orig.dataset.novoForm ? document.getElementById(orig.dataset.novoForm) : null;
    const box = el("div", {className: "local3-caixa"});
    const sp = el("select"), sa = el("select"), ss = el("select");
    const tp = el("input", {placeholder: "nome do novo prédio", hidden: true});
    const ta = el("input", {placeholder: "novo andar (ex.: 6º andar)", hidden: true});
    const ts = el("input", {placeholder: "nova sala (ex.: 627)", hidden: true});
    const usar = el("button", {type: "button", className: "btn sec", textContent: "Usar esta sala", hidden: true});
    const rot = (t, ...filhos) => { const l = el("label"); l.append(t, ...filhos); return l; };
    box.append(rot("Prédio", sp, tp), rot("Andar", sa, ta), rot("Sala", ss, ts), usar);
    orig.hidden = true; orig.style.display = "none"; orig.after(box);

    const predioNovo = () => sp.value === NOVO, andarNovo = () => predioNovo() || sa.value === NOVO;
    function porPredio(){ return itens.filter(i => i.p === sp.value); }
    function porAndar(){ return porPredio().filter(i => i.a === sa.value); }

    function atualizarAndares(manter){
      const lista = predioNovo() ? [] : unicos(porPredio().map(i => i.a));
      encher(sa, lista.map(a => [a, a || "(sem andar)"]), lista.length === 1 ? null : "— escolha —", formNovo && "outro andar…");
      if (manter !== undefined && lista.includes(manter)) sa.value = manter;
      if (predioNovo()) sa.value = NOVO;
      atualizarSalas();
    }
    function atualizarSalas(manter){
      const lista = andarNovo() ? [] : porAndar();
      encher(ss, lista.map(i => [i.pk, i.s]), lista.length ? "— escolha —" : null, formNovo && "nova sala…");
      if (manter) ss.value = manter;
      if (andarNovo() || (!lista.length && formNovo)) ss.value = NOVO;
      visiveis();
    }
    function visiveis(){
      tp.hidden = !predioNovo(); ta.hidden = !andarNovo(); ts.hidden = ss.value !== NOVO; usar.hidden = ss.value !== NOVO;
      sa.disabled = predioNovo(); ss.disabled = andarNovo();
    }
    function escolher(){
      if (ss.value && ss.value !== NOVO){
        if (orig.value !== ss.value){ orig.value = ss.value; orig.dispatchEvent(new Event("change", {bubbles: true})); }
      } else orig.value = "";   // sem evento: escolher outro prédio/andar não deve recarregar a página
      visiveis();
    }

    const predios = unicos(itens.map(i => i.p));
    encher(sp, predios.map(p => [p, p || "(sem prédio)"]), predios.length === 1 ? null : "— escolha —", formNovo && "outro prédio…");
    const atual = itens.find(i => i.pk === orig.value);
    if (atual){ sp.value = atual.p; atualizarAndares(atual.a); sa.value = atual.a; atualizarSalas(atual.pk); }
    else atualizarAndares();

    sp.onchange = () => { atualizarAndares(); escolher(); };
    sa.onchange = () => { atualizarSalas(); escolher(); };
    ss.onchange = () => { escolher(); if (ss.value === NOVO) ts.focus(); };
    usar.onclick = () => {
      if (!ts.value.trim()) { ts.focus(); return; }
      if (predioNovo() && !tp.value.trim()) { tp.focus(); return; }
      formNovo.elements.predio.value = predioNovo() ? tp.value : sp.value;
      formNovo.elements.andar.value = andarNovo() ? ta.value : sa.value;
      formNovo.elements.sala.value = ts.value;
      formNovo.submit();
    };
  }
  document.addEventListener("DOMContentLoaded", () => document.querySelectorAll("select.local3").forEach(montar));
})();
