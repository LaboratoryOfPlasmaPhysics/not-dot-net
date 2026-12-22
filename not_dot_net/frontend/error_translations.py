"""locale -> {English message template raised by the backend: translation}.

Keyed on the English, like the Services glossary: a reworded message falls
back to its English until its entry is updated, and a test flags the stale
entry. Values in braces must match the template's.
"""

ERROR_TRANSLATIONS: dict[str, dict[str, str]] = {"fr": {
    # Bookings
    "Resource name '{name}' already exists": "Une ressource nommée « {name} » existe déjà",
    "Retire the resource before deleting it": "Retirez la ressource du service avant de la supprimer",
    "Resource has upcoming bookings — migrate or cancel them first":
        "La ressource a des réservations à venir : déplacez-les ou annulez-les d'abord",
    "Cannot change status from {current} to {target}": "Impossible de passer de l'état {current} à {target}",
    "This person has no AD account": "Cette personne n'a pas de compte AD",
    "This group can't be changed from here": "Ce groupe ne peut pas être modifié ici",
    "This request is no longer pending": "Cette demande n'est plus en cours",
    "End date must be after start date": "La date de fin doit suivre la date de début",
    "Cannot book in the past": "Impossible de réserver dans le passé",
    "Bookings must start at least {days} days from today":
        "Une réservation doit commencer au moins {days} jours après aujourd'hui",
    "Booking cannot exceed {days} days": "Une réservation ne peut pas dépasser {days} jours",
    "Resource is not active": "Cette ressource n'est pas en service",
    "Requested dates are outside the offered availability window":
        "Ces dates sont hors de la période où le bureau est proposé",
    "This resource is already booked or within the {days}-day setup buffer":
        "Cette ressource est déjà réservée, ou dans les {days} jours de préparation",
    "Booking not found": "Réservation introuvable",
    "Booking is already on this resource": "La réservation est déjà sur cette ressource",
    "Target resource is not active": "La ressource choisie n'est pas en service",
    "'{name}' is already booked or within the setup buffer in that period":
        "« {name} » est déjà réservé, ou en préparation, sur cette période",
    "A booking falls within this window — cancel it before revoking":
        "Une réservation tombe dans cette période : annulez-la avant de retirer l'offre",
    # Employment history
    "Tenure end date cannot be before start date": "La fin d'une période d'emploi ne peut pas précéder son début",
    "The request has no start date": "La demande n'a pas de date de début",
    "Tenure periods cannot overlap": "Les périodes d'emploi ne peuvent pas se chevaucher",
    # Public pages and floor plans
    "Invalid slug: use lowercase letters, numbers, and hyphens only":
        "Adresse invalide : uniquement des minuscules, des chiffres et des tirets",
    "Page with slug '{slug}' already exists": "Une page à l'adresse « {slug} » existe déjà",
    "The two versions of a page must be in different languages":
        "Les deux versions d'une page doivent être dans des langues différentes",
    "Invalid image": "Image illisible",
    "Floor plan name '{name}' already exists": "Un plan nommé « {name} » existe déjà",
    # Phone numbers
    "Phone number is empty": "Le numéro de téléphone est vide",
    "Could not parse phone number: {error}": "Numéro de téléphone illisible : {error}",
    "Invalid phone number: {value!r}": "Numéro de téléphone invalide : {value!r}",
    "{value!r} is not an email address": "{value!r} n'est pas une adresse e-mail",
    "{value!r} is not a date: use YYYY-MM-DD": "{value!r} n'est pas une date : utilisez AAAA-MM-JJ",
    # Personnel history import
    "row {line}: {field} must be ISO YYYY-MM-DD, got {value!r}":
        "ligne {line} : {field} doit être au format AAAA-MM-JJ, reçu {value!r}",
    "row {line}: missing required column(s): {missing}": "ligne {line} : colonne(s) obligatoire(s) manquante(s) : {missing}",
    "row {line}: end_date {end} is before start_date {start}": "ligne {line} : end_date {end} précède start_date {start}",
    # Requests
    "Cannot act on a request with status '{status}'": "Impossible d'agir sur une demande à l'état « {status} »",
    "Only in-progress requests can be cancelled": "Seules les demandes en cours peuvent être annulées",
    "Only in-progress requests can be re-notified": "Seules les demandes en cours peuvent être relancées",
}}
