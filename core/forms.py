from django import forms

from .form_rendering import StorefrontFormMixin
from .turnstile import TurnstileFormMixin


class ContactForm(TurnstileFormMixin, StorefrontFormMixin, forms.Form):
    turnstile_action = "contact"
    full_name = forms.CharField(
        label="Nom",
        max_length=160,
        widget=forms.TextInput(attrs={"autocomplete": "name", "placeholder": "Ton nom"}),
    )
    email = forms.EmailField(
        label="Adresse e-mail",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "toi@exemple.fr"}),
    )
    phone = forms.CharField(
        label="Téléphone",
        max_length=40,
        required=False,
        widget=forms.TelInput(attrs={"autocomplete": "tel", "placeholder": "+594 …"}),
    )
    SUBJECTS = [
        ("commande", "Suivi de ma commande"),
        ("livraison", "Livraison ou retrait"),
        ("motif", "Question sur un motif"),
        ("pose", "Pose, tenue ou retrait du tatouage"),
        ("retour", "Annulation ou remboursement"),
        ("compte", "Mon espace client"),
        ("pro", "Partenariat ou demande professionnelle"),
        ("autre", "Autre"),
    ]
    OTHER = "autre"

    subject = forms.ChoiceField(label="Sujet", choices=[("", "Choisis un sujet"), *SUBJECTS])
    subject_other = forms.CharField(
        label="Précise ton sujet",
        max_length=140,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "En quelques mots", "data-subject-other": ""}),
    )
    message = forms.CharField(
        label="Ton message",
        max_length=5000,
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Comment pouvons-nous t'aider ?"}),
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Required when "Autre" is chosen (see clean): not labelled "facultatif" (forms/field.html).
        self.fields["subject_other"].conditionally_required = True

    def clean_subject_other(self):
        return " ".join(self.cleaned_data["subject_other"].split())

    def clean(self):
        cleaned = super().clean()
        subject = cleaned.get("subject")
        if subject == self.OTHER:
            if not cleaned.get("subject_other"):
                self.add_error("subject_other", "Indique en quelques mots le sujet de ton message.")
            cleaned["subject_label"] = cleaned.get("subject_other", "")
        elif subject:
            cleaned["subject_label"] = dict(self.SUBJECTS)[subject]
        return cleaned

