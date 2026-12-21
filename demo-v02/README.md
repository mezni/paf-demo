# Démonstration V1 — Plateforme Agentique Fédérée

## URL de accès

- **Interface chat** : <http://localhost:8080/chat>
- **Interface admin** : <http://localhost:8080/admin>

---

## Scénario de test — Alice (equipe-a) et Bob (equipe-b)

### 1. Lancement parallèle

1. Démarrer l'environnement Docker Compose :
   ```bash
   cd /home/dali/WORK/paf-demo
   docker-compose -f docker-compose.yml up -d
   ```

2. Ouvrir deux navigateurs (ou deux onglets séparés) :

   * **Alice** : aller à <http://localhost:8080/chat> en identifiant `equipe-a` (ou token `alice-token`)
   * **Bob** : aller à <http://localhost:8080/chat> en identifiant `equipe-b` (ou token `bob-token`)

### 2. Migration parallèle de todo-html

Dans chaque fenêtre de chat, envoyer la même requête :
```
Réécris mon application Todo HTML en FastAPI + Jinja2.
```

**Résultat attendu :**
- Chaque utilisateur reçoit son propre **espace de travail isolé** (`./storage/workspaces/{alice,bob}/`).
- Le chat affiche les étapes en temps réel : analyse → génération → revue QA → terminé.
- Aucune fuite d'historique ni de fichiers entre Alice et Bob (vérifier dans les dossiers respectifs).

### 3. Vérification de l'isolation des workspaces

Après la complétion de la migration, vérifier que les dossiers sont bien séparés :

```bash
ls -la ./storage/workspaces/
```

Attendu :
```
./storage/workspaces/alice/    (codes, rapports, traces pour Alice)
./storage/workspaces/bob/      (codes, rapports, traces pour Bob)
```

Chaque dossier doit contenir :
- `main.py` (code FastAPI généré)
- `templates/index.html` (template Jinja2)
- `rapport-quality.json` (résumé qualité)
- `trace-execution.log` (journal détaillé avec `correlation_id`)

### 4. Interface admin — Désactivation du qa-agent

1. Ouvrir <http://localhost:8080/admin>
2. Aller dans la section **Agents** ou **Catalogue**.
3. Désactiver ou supprimer le `qa-agent` (ou définir son statut sur `inactive`).
4. Ou bien, dans la ligne de commande :
   ```bash
   # Exemple selon l'API admin
   curl -X POST http://localhost:8080/admin/agents/qa-agent/disable \
        -H "Authorization: Bearer alice-token"
   ```

### 5. Tester le retour 403 Forbidden

Après avoir désactivé le `qa-agent` :

1. Dans la fenêtre **Alice** (équipe-a), renvoyer la même requête :
   ```
   Réécris mon application Todo HTML en FastAPI + Jinja2.
   ```

2. **Résultat attendu :**
   - Si le système applique correctement les ACL par tenant, Alice reçoit une réponse **`403 Forbidden`** car l'agent de révision est désactivé (ou elle n'a pas la permission de contourner le QA).
   - Le message d'erreur doit être clair : *"Agent qa-agent disabled"* ou *"Insufficient permissions to skip QA review"*.

3. Répéter l'opération depuis la fenêtre **Bob** (équipe-b) : même comportement `403 Forbidden`.

### 6. Relancer un message dans /chat

Après avoir constaté le `403` :

1. Laisser le qa-agent désactivé ou le réactiver depuis l'admin.
2. Envoyer une nouvelle requête dans le chat.
3. Vérifier que le système rappelle la contrainte de gouvernance :
   - Si qa-agent est **désactivé** : le code est généré sans revue de sécurité (mode "rapide").
   - Si qa-agent est **réactivé** : la génération s'arrête le temps que l'agent QA termine sa vérification (timeouts, max_hops, etc.).

---

## Résumé des vérifications

| Étape | Objectif | Attendu |
|------|----------|---------|
| Parallel chat (Alice/Bob) | Test multi-utilisateurs | Workspaces isolés, historiques séparés |
| ./storage/workspaces/ | Vérification fichiers | Dossiers `alice/` et `bob/` distincts |
| Admin → désactiver qa-agent | Test gouvernance | ACL respectées |
| Relancer /chat après 403 | Vérifier contrainte | Erreur `403 Forbidden` claire |

---

> **Note :** Ce README décrit le scénario de démo V1. Pour les versions ultérieures (Phase 2 fédération multi-domaines, Phase 3 production), consulter les docs dédiées.