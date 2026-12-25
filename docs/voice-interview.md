---
audience: utilisateur
---

# Vocal : questions et entretien de cadrage

Cette page décrit ce que la page « Assistant » du cockpit montre quand l'orchestrateur pose une question.

## Ce que la page affiche

- Une question de l'orchestrateur est une carte : son texte d'origine, la raison pour laquelle elle vous
  revient, et le choix recommandé quand il y en a un. « Écouter » la dit à voix haute ; le texte parlé
  (bref, sans code ni chemin) ne sert qu'à l'audio.
- Un clic sur une option l'envoie comme réponse ; « Répondre avec mes mots » permet de l'écrire.
- Une question réservée à l'humain (permission, fusion, action destructive) ne se tranche pas en un clic : bouton
  ou texte écrit, la page redit la question et la réponse, et n'envoie rien avant « Oui, je confirme ». Une
  question est réservée sauf si le serveur dit explicitement le contraire.
- Pendant un appel, la carte ferme le micro ; il se rouvre une fois la demande tranchée à l'écran.

## Entretien de cadrage

- Pendant un entretien en cours, l'orchestrateur pose une seule question courte par message.
- Un message de la personne pendant un entretien marque les questions d'entretien en attente comme répondues,
  à l'affichage seulement : rien n'est consigné dans le cadrage par ce geste. C'est l'orchestrateur qui consigne
  la réponse transcrite avec `grimoire cadrage interview answer`.
- L'état des angles (ouvert, couvert, écarté) se lit par `GET voice/interview`, en lecture seule ; la page ne
  l'affiche pas. Un état
  d'entretien illisible, de plus de 1 Mio, hors du projet ou qui n'est pas un fichier ordinaire (lien, FIFO, périphérique) donne une ligne d'erreur, sans jamais bloquer. Seuls les dossiers à nom de chantier sûr qui portent un `entretien.json` comptent dans la limite de cinquante.
