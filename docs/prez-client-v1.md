# Plateforme Agentique Fédérée
### Démonstrateur multi-utilisateurs (Docker)

**Objectif :** Passer d'un simple chatbot à une plateforme gouvernée où plusieurs équipes utilisent des agents spécialisés, isolés et interopérables.

<style>
.sectionTitle {
  color: #2b6cb0;
  border-bottom: 2px solid #2b6cb0;
  padding-bottom: 0.5rem;
}
</style>

---
## 1. Le problème que nous résolvons

Aujourd'hui, les usages IA isolés atteignent vite leurs limites en entreprise :

* **Un LLM seul parle, mais n'agit pas** de manière fiable sur des dépôts ou outils métiers.
* **L'anarchie multi-agents** : chaque équipe crée ses propres scripts sans gouvernance, ni contrôle des coûts.
* **Risques de sécurité et de fuite** : pas d'isolation claire entre utilisateurs ou départements.
* **Silos techniques** : difficile de faire collaborer des agents développés avec des outils différents.

:::note Thématiques
Cette section pose les fondations pour repenser l'expérience IA en entreprise.
:::

---
## 2. Notre réponse : la plateforme fédérée

Une séparation stricte entre **ceux qui conçoivent** et **ceux qui utilisent** :

* **Plan Admin (Design — fait une seule fois)**  
  L'administrateur publie le catalogue d'agents, les versions, les permissions (ACL) et les garde-fous (`max_hops`, quotas).
* **Plan Chat (Exécution — multi-utilisateurs)**  
  Les utilisateurs (**Alice**, **Bob**) interagissent simplement via un **chat temps réel** sans jamais toucher à la configuration technique.
* **Fédération**  
  Chaque agent est indépendant et expose un contrat standard (`/manifest`, `/invoke`).

:::note Architecture en deux plans
La clarté du séparation Design/Exécution permet une gouvernance efficace tout en restant flexible.
:::

---
## 3. Cas d'usage de la démo

### Migration d'une application Todo (`HTML` → `FastAPI + Jinja2`)

* **Alice (`equipe-a`)** et **Bob (`equipe-b`)** utilisent la plateforme **en parallèle**.
* Chacun demande via le chat de réécrire une application Todo HTML existante en Python/FastAPI.
* **Résultat :** chaque session obtient son propre **espace de travail isolé** avec le code généré, un rapport qualité et une trace complète d'exécution.

---
## 4. Architecture fonctionnelle

```mermaid
flowchart TB
    subgraph Admin["Plan Admin (Design — 1 fois)"]
        ADM["Administrateur"] --> REG[("Catalogue / Registre\n(versions, scopes, ACL)")]
    end

    subgraph Runtime["Plan Chat (Multi-utilisateurs)"]
        A["Alice (equipe-a)"] --> CHAT["UI Chat + SSE/WebSocket"]
        B["Bob (equipe-b)"] --> CHAT
        CHAT <--> GW["Gateway / Orchestrateur léger\n(Auth, quotas, routage)"]
    end

    subgraph Agents["Agents fédérés (Docker, stateless)"]
        DEV["dev-migrator\n(HTML -> FastAPI)"]
        QA["qa-reviewer\n(lecture seule, sécurité)"]
    end

    subgraph Isolation["Isolation & Audit"]
        WS[("Workspaces isolés\n/tenant/session")]
        DB[("Postgres + Redis\n(chat, audit, quotas)")]
    end

    GW -.-> REG
    GW --> DEV
    GW --> QA
    DEV --> WS
    QA -.-> WS
    GW <--> DB
```

:::note Flux de conception vers exécution
Le Gateway est le pont entre la conception administrative et l'exécution utilisateur, assurant routage et respect des quotas.
:::

---
## 4. Vue d'ensemble applicative

```mermaid
flowchart TB
    subgraph Client["Couche Présentation (Multi-utilisateurs)"]
        ADM_UI["Console Admin\n(Design / Catalogue)"]
        CHAT_UI["UI Chat Temps Réel\n(Alice / Bob — SSE/WS)"]
    end

    subgraph AppCore["Couche Applicative (Gateway / Orchestrateur)"]
        AUTH["Auth & Identity Middleware\n(JWT/Token -> tenant_id, user_id)"]
        CHAT_API["Chat & Session Service\n(historique, HITL, idempotence)"]
        ORCH["Orchestrateur léger\n(chaînage, max_hops, timeouts)"]
        CAT_API["Catalog / Registry Service\n(versions, scopes, ACL)"]
    end

    subgraph AgentsApp["Couche Agents Fédérés (Conteneurs stateless)"]
        DEV["dev-agent\n(/manifest, /invoke)\nHTML -> FastAPI/Jinja2"]
        QA["qa-agent\n(/manifest, /invoke)\nLecture seule, AST, XSS"]
        PKG["packager-agent (opt.)\n(diff / archive par session)"]
    end

    subgraph DataApp["Couche Données & Isolation"]
        PG[("PostgreSQL\n(catalog, sessions, audit)")]
        RD[("Redis\n(rate limit, locks, SSE bus)")]
        WS[("Workspaces\n/workspaces/tenant/session")]
    end

    ADM_UI --> CAT_API
    CHAT_UI --> AUTH --> CHAT_API --> ORCH
    ORCH -.->|"Lit config figée"| CAT_API
    ORCH -->|"POST /invoke"| DEV
    ORCH -->|"POST /invoke (RO)"| QA
    ORCH -.->|"Optionnel"| PKG

    DEV --> WS
    QA -.-> WS
    PKG -.-> WS

    CHAT_API <--> PG
    CAT_API <--> PG
    ORCH <--> RD
```

*Note : cette vue en couches (layers) complète le diagramme d'architecture de section 4 en montrant la séparation logique entre l'interface utilisateur, la couche orchestratrice, les agents isolés et le stockage de données.*

---

## 5. Vue d'ensemble détaillée en couches

```mermaid
flowchart TB
    subgraph Client["Couche Présentation (Multi-utilisateurs)"]
        ADM_UI["Console Admin\n(Design / Catalogue)"]
        CHAT_UI["UI Chat Temps Réel\n(Alice / Bob — SSE/WS)"]
    end

    subgraph AppCore["Couche Applicative (Gateway / Orchestrateur)"]
        AUTH["Auth & Identity Middleware\n(JWT/Token -> tenant_id, user_id)"]
        CHAT_API["Chat & Session Service\n(historique, HITL, idempotence)"]
        ORCH["Orchestrateur léger\n(chaînage, max_hops, timeouts)"]
        CAT_API["Catalog / Registry Service\n(versions, scopes, ACL)"]
    end

    subgraph AgentsApp["Couche Agents Fédérés (Conteneurs stateless)"]
        DEV["dev-agent\n(/manifest, /invoke)\nHTML -> FastAPI/Jinja2"]
        QA["qa-agent\n(/manifest, /invoke)\nLecture seule, AST, XSS"]
        PKG["packager-agent (opt.)\n(diff / archive par session)"]
    end

    subgraph DataApp["Couche Données & Isolation"]
        PG[("PostgreSQL\n(catalog, sessions, audit)")]
        RD[("Redis\n(rate limit, locks, SSE bus)")]
        WS[("Workspaces\n/workspaces/tenant/session")]
    end

    ADM_UI --> CAT_API
    CHAT_UI --> AUTH --> CHAT_API --> ORCH
    ORCH -.->|"Lit config figée"| CAT_API
    ORCH -->|"POST /invoke"| DEV
    ORCH -->|"POST /invoke (RO)"| QA
    ORCH -.->|"Optionnel"| PKG

    DEV --> WS
    QA -.-> WS
    PKG -.-> WS

    CHAT_API <--> PG
    CAT_API <--> PG
    ORCH <--> RD
```

*Note : vue en couches complémentaire montrant le flux complet des requêtes de l'interface utilisateur jusqu'au stockage de données, en passant par l'authentification, l'orchestration et les agents isolés.*

---

## 6. Rôle des composants

| Composant | Responsabilité | Isolation / Sécurité |
|-----------|---------------|----------------------|
| Gateway / Orchestrateur | Authentification, routage, flux temps réel (SSE/WS), anti-boucle (max_hops) | Force tenant_id et session_id côté serveur |
| Catalogue Admin | Liste des agents actifs, versions et droits d'accès | Non modifiable depuis le chat |
| dev-migrator | Analyse le HTML source et génère main.py + templates/index.html | Écriture limitée au workspace de la session |
| qa-reviewer | Vérifie la syntaxe, les routes et les risques (ex. XSS) | Accès en lecture seule |

---

| Composant | Responsabilité | Isolation / Sécurité |
|-----------|---------------|----------------------|
| Gateway / Orchestrateur | Authentification, routage, flux temps réel (SSE/WS), anti-boucle (max_hops) | Force tenant_id et session_id côté serveur |
| Catalogue Admin | Liste des agents actifs, versions et droits d'accès | Non modifiable depuis le chat |
| dev-migrator | Analyse le HTML source et génère main.py + templates/index.html | Écriture limitée au workspace de la session |
| qa-reviewer | Vérifie la syntaxe, les routes et les risques (ex. XSS) | Accès en lecture seule |

---
## 6. Runtime : où tournent les agents ?

**Demo V1 (Docker Compose)** : chaque agent s'exécute dans son propre conteneur isolé avec limites CPU/RAM, timeouts et réseau interne dédié.

Agnostique au framework : un agent peut utiliser LangGraph, un autre du FastAPI pur — la Gateway ne voit que le contrat standard.

Code généré sécurisé : le conteneur d'agent écrit les fichiers, mais n'exécute jamais le code produit par l'utilisateur dans son propre environnement.

---
## 7. Déroulement de la démonstration (en direct)

Authentification : Alice (equipe-a) et Bob (equipe-b) ouvrent chacun leur session de chat.

Lancement parallèle : les deux demandent la migration de todo-html.

Suivi temps réel : le chat affiche les étapes (analyse → génération → revue QA → terminé).

Preuves affichées :
- Aucun mélange d'historique ni de fichiers entre Alice et Bob.
- Traces corrélées (correlation_id) de bout en bout.
- Validation possible avant livraison (ou export de diff).

---
## 8. Feuille de route

| Phase | Description |
|-------|-------------|
| **Phase 1 — POC Docker (actuelle)** | Gateway + Chat SSE + Catalogue Admin + dev-migrator + qa-reviewer sur un seul hôte. |
| **Phase 2 — Fédération multi-domaines** | Déploiement d'agents sur des hôtes/organisations distincts (mTLS, politiques inter-domaines). |
| **Phase 3 — Production** | Kubernetes, runners éphémères pour exécuter les tests (pytest), observabilité avancée et gestion des coûts par tenant.

---
## 9. Prochaines étapes

- Valider le scénario de démo (todo-html → FastAPI + HTML).
- Confirmer les contraintes d'hébergement et d'authentification cible (jeton démo vs OIDC/Keycloak).
- Déployer le docker-compose V1 pour une première revue interactive.

<style>
footer: "Plateforme Agentique Fédérée • Démonstrateur Docker • 2026"
</style>
