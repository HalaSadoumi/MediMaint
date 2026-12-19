"""Interface Streamlit de MediMaint AI. Usage : uv run streamlit run frontend/app.py"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from frontend.client import ApiError, call

st.set_page_config(page_title="MediMaint AI", page_icon=":material/medical_services:", layout="wide")
STATUS = {"answered": ("Réponse sourcée", "green"), "needs_clarification": ("Précision nécessaire", "orange"),
          "abstained": ("Abstention", "gray"), "refused": ("Accès refusé", "red")}


def api(method: str, path: str, **kwargs):
    return call(method, path, st.session_state.auth["access_token"], **kwargs)


def bullet_block(title: str, items: list[str]) -> None:
    if items:
        st.markdown(f"**{title}**")
        for item in items:
            st.markdown(f"- {item}")


def show_citation(citation: dict, key: str) -> None:
    doc, page, element = citation["document_id"], citation["page"], citation["element_id"]
    with st.expander(f"{doc}, page {page} ({element})", icon=":material/description:"):
        if not st.toggle("Afficher la source", key=f"src-{key}"):
            return
        try:
            info = api("GET", f"/documents/{doc}/elements/{element}")
            left, right = st.columns([2, 3])
            left.markdown(f"**{info['document_title']}**")
            left.caption(info["title"])
            left.text(info["text"])
            left.caption(f"{info['publisher']}. {info['licence']}. [Document original]({info['url']})")
            right.image(api("GET", f"/documents/{doc}/pages/{page}", raw=True), caption=f"Page {page}")
        except ApiError as exc:
            st.error(str(exc))


def show_approval(result: dict, key: str) -> None:
    proposal = result["response"]["proposed_action"]
    with st.container(border=True):
        st.markdown(f"**Ticket à valider pour {proposal['equipment_id']}** (rien n'est encore créé)")
        title = st.text_input("Titre", proposal["title"], max_chars=200, key=f"t-{key}-{proposal['content_sha256']}")
        text = st.text_area("Description", proposal["description"], height=200, max_chars=4000,
                            key=f"d-{key}-{proposal['content_sha256']}")
        changed = title.strip() != proposal["title"] or text.strip() != proposal["description"]
        a, b, c = st.columns(3)
        decision = None
        if changed:
            st.info("Contenu modifié : enregistrez-le, puis approuvez la nouvelle version.")
        if a.button("Enregistrer la modification", disabled=not changed, key=f"e-{key}"):
            decision = {"action": "edit", "title": title, "description": text}
        if b.button("Approuver et créer", type="primary", disabled=changed, key=f"a-{key}"):
            decision = {"action": "approve", "content_sha256": proposal["content_sha256"]}
        if c.button("Rejeter", key=f"r-{key}"):
            decision = {"action": "reject"}
        if decision:
            try:
                st.session_state.results[result["run_id"]] = api("POST", f"/runs/{result['run_id']}/decision",
                                                                 json=decision)
                st.rerun()
            except ApiError as exc:
                st.error(str(exc))


def show_result(result: dict) -> None:
    result = st.session_state.results.get(result["run_id"], result)
    response, key = result["response"], result["run_id"]
    label, color = STATUS[response["status"]]
    st.badge(label, color=color)
    st.markdown(response["answer"])
    if response["clarification_question"]:
        st.info(response["clarification_question"])
    bullet_block("Observé sur la photo", response["visual_observations"])
    bullet_block("Hypothèses non confirmées", response["hypotheses"])
    bullet_block("À vérifier", response["uncertainties"])
    if response["citations"]:
        st.markdown("**Sources**")
        for i, citation in enumerate(response["citations"]):
            show_citation(citation, f"{key}-{i}")
    if result.get("history"):
        with st.expander("Incidents comparables (rapports publics FDA)", icon=":material/history:"):
            st.dataframe(pd.DataFrame(result["history"]), hide_index=True)
    ticket = result.get("ticket")
    if ticket and ticket["status"] in ("created", "already_created"):
        st.success(f"Ticket {ticket['id']} créé.")
    elif ticket:
        st.error(ticket["detail"])
    if result["awaiting_approval"]:
        show_approval(result, key)
    st.caption(result["disclaimer"])


def equipment_options() -> dict[str, str]:
    return {e["id"]: f"{e['name']} ({e['id']})" for e in api("GET", "/equipment")}


def page_assistant() -> None:
    st.title("Assistant de maintenance")
    options = equipment_options()
    choice = st.selectbox("Équipement concerné", [None, *options],
                          format_func=lambda x: options.get(x, "Non précisé (ou visible sur la photo)"),
                          help="Nécessaire pour consulter l'historique ou préparer un ticket.")
    for item in st.session_state.chat:
        with st.chat_message("user"):
            st.markdown(item["question"])
            if item.get("photo"):
                st.image(item["photo"], width=280)
        with st.chat_message("assistant", avatar=":material/medical_services:"):
            show_result(item["result"])
    if not st.session_state.chat:
        st.markdown("Exemples : « Le concentrateur émet un bruit de claquement, que vérifier ? » "
                    "ou « Aucun débit en sortie. Consulte l'historique et prépare un ticket. »")
    prompt = st.chat_input("Posez une question ou joignez une photo", accept_file=True,
                           file_type=["jpg", "jpeg", "png", "webp"])
    if prompt:
        question = prompt.text.strip() or "Identifie cet équipement et indique les vérifications documentées utiles."
        photo = prompt.files[0].getvalue() if prompt.files else None
        files = {"photo": ("photo", photo)} if photo else None
        data = {"question": question} | ({"equipment_id": choice} if choice else {})
        try:
            with st.spinner("Recherche dans les documents et vérification des sources…"):
                result = api("POST", "/ask", data=data, files=files)
            st.session_state.chat.append({"question": question, "photo": photo, "result": result})
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))


def page_equipment() -> None:
    st.title("Équipements et tickets")
    options = equipment_options()
    choice = st.selectbox("Équipement", list(options), format_func=options.get)
    st.subheader("Tickets ouverts")
    try:
        tickets = api("GET", f"/equipment/{choice}/tickets")
        if tickets:
            st.dataframe(pd.DataFrame(tickets), hide_index=True)
        else:
            st.write("Aucun ticket ouvert. Demandez à l'assistant d'en préparer un.")
        st.subheader("Incidents comparables")
        st.caption("Rapports publics FDA MAUDE sur la même classe d'appareil. Ils ne décrivent pas votre appareil.")
        history = api("GET", f"/equipment/{choice}/history")
        st.dataframe(pd.DataFrame(history), hide_index=True)
    except ApiError as exc:
        st.error(str(exc))


def page_documents() -> None:
    st.title("Bibliothèque documentaire")
    docs = api("GET", "/documents")
    st.caption(f"{len(docs)} documents accessibles avec votre profil.")
    st.dataframe(pd.DataFrame(docs), hide_index=True,
                 column_config={"url": st.column_config.LinkColumn("Source officielle")})
    choice = st.selectbox("Ouvrir un document", [d["document_id"] for d in docs],
                          format_func={d["document_id"]: d["title"] for d in docs}.get)
    pages = next(d["pages"] for d in docs if d["document_id"] == choice)
    page = st.number_input("Page", 1, pages) if pages > 1 else 1
    st.image(api("GET", f"/documents/{choice}/pages/{page}", raw=True))


def page_history() -> None:
    st.title("Mes échanges")
    rows = api("GET", "/conversations")
    if not rows:
        st.write("Aucun échange enregistré.")
    for row in rows:
        with st.expander(f"{row['created_at'][:16].replace('T', ' ')} : {row['question'][:90]}"):
            show_result(row["result"])


def page_supervision() -> None:
    st.title("Supervision")
    data = api("GET", "/stats")
    cols = st.columns(4)
    for col, label, value in zip(cols, ("Demandes", "Erreurs", "Latence médiane", "Latence p95"),
                                 (data["runs"], data["errors"], f"{data['latency_median_s'] or 0:.1f} s",
                                  f"{data['latency_p95_s'] or 0:.1f} s"), strict=True):
        col.metric(label, value)
    st.subheader("Statuts")
    st.dataframe(pd.DataFrame(list(data["by_status"].items()), columns=["Statut", "Nombre"]), hide_index=True)
    st.subheader("Versions actives")
    st.json(data["versions"])
    st.subheader("Accès refusés")
    st.dataframe(pd.DataFrame(data["denied"]), hide_index=True)


def login() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center, st.form("login"):
        st.title("MediMaint AI")
        st.write("Assistant documentaire pour la maintenance des équipements médicaux")
        username = st.text_input("Identifiant")
        password = st.text_input("Mot de passe", type="password")
        if st.form_submit_button("Se connecter", type="primary"):
            try:
                auth = call("POST", "/auth/login", json={"username": username.strip(), "password": password})
                st.session_state.update(auth=auth, chat=[], results={})
                st.rerun()
            except ApiError as exc:
                st.error(str(exc))


if "auth" not in st.session_state:
    login()
else:
    auth = st.session_state.auth
    with st.sidebar:
        st.markdown("## MediMaint AI")
        st.caption(auth["full_name"])
        st.caption("Accès : " + ", ".join(auth["groups"]))
        if st.button("Se déconnecter"):
            st.session_state.clear()
            st.rerun()
    pages = [st.Page(page_assistant, title="Assistant", icon=":material/chat:"),
             st.Page(page_equipment, title="Équipements", icon=":material/build:"),
             st.Page(page_documents, title="Documents", icon=":material/library_books:"),
             st.Page(page_history, title="Mes échanges", icon=":material/history:")]
    if auth["role"] == "responsable":
        pages.append(st.Page(page_supervision, title="Supervision", icon=":material/monitoring:"))
    try:
        st.navigation(pages).run()
    except ApiError as exc:
        st.error(str(exc))
        if "Session" in str(exc):
            st.session_state.clear()
            st.rerun()
