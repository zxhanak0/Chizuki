import datetime
import json
import re
import sqlite3

import discord
from discord import app_commands

RECRUITMENT_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/recruitment.png"

POSTS = {
    "moderateur": ("🛡️", "Modérateur"),
    "helper": ("💬", "Helper"),
    "animateur": ("🎁", "Animateur"),
    "creator": ("⭐", "Content Creator"),
}

# Questions reprises des formulaires fournis par l'utilisatrice.
# Chaque entrée est (intitulé, obligatoire).
DEFAULT_QUESTIONS = {
    "moderateur": [
        ("Âge et disponibilités", True),
        ("Expérience en modération ?", True),
        ("Que fais-tu face à un raid ?", True),
        ("Pourquoi toi ?", True),
    ],
    "helper": [
        ("Âge et disponibilités", True),
        ("Ta connaissance d'AOTR (niveau, heures)", True),
        ("Comment aiderais-tu un nouveau ?", True),
    ],
    "animateur": [
        ("Âge et disponibilités", True),
        ("Idées d'animations", True),
        ("Expérience en animation ?", False),
    ],
    "creator": [
        ("Lien de ta chaîne", True),
        ("Abonnés / vues moyennes", True),
    ],
}


def setup_recruitment_system(bot, db, cursor, get_guild_config, color=discord.Color.red()):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS recruitment_config (
            guild_id INTEGER NOT NULL,
            post_key TEXT NOT NULL,
            manager_role_id INTEGER,
            staff_role_id INTEGER,
            questions_json TEXT NOT NULL DEFAULT '[]',
            updated_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, post_key)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS recruitment_tickets (
            channel_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            post_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            claimed_by INTEGER,
            created_at INTEGER NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS staff_dossiers (
            dossier_id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            post_key TEXT NOT NULL,
            role_id INTEGER NOT NULL,
            recruited_by INTEGER NOT NULL,
            recruited_at INTEGER NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            UNIQUE(guild_id, user_id)
        )
    """)
    # Extension des dossiers : salon privé, grade interne et demande de promotion.
    cursor.execute("PRAGMA table_info(staff_dossiers)")
    dossier_columns = {row[1] for row in cursor.fetchall()}
    if "channel_id" not in dossier_columns:
        cursor.execute("ALTER TABLE staff_dossiers ADD COLUMN channel_id INTEGER")
    if "grade" not in dossier_columns:
        cursor.execute("ALTER TABLE staff_dossiers ADD COLUMN grade TEXT NOT NULL DEFAULT 'debutant'")
    if "pending_grade" not in dossier_columns:
        cursor.execute("ALTER TABLE staff_dossiers ADD COLUMN pending_grade TEXT")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS staff_dossier_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL, actor_id INTEGER NOT NULL,
            action TEXT NOT NULL, created_at INTEGER NOT NULL
        )
    """)
    db.commit()

    TEAM_CATEGORIES = {
        "moderateur": ("📁・CASIERS MODÉRATION", 0x4169E1),
        "animateur": ("📁・CASIERS ANIMATION", 0xFFD43B),
        "helper": ("📁・CASIERS HELPER", 0xE8B8C8),
    }
    GRADE_LABELS = {"debutant": "Débutant", "confirme": "Confirmé", "aguerri": "Aguerri"}
    GRADE_ORDER = ["debutant", "confirme", "aguerri"]

    def now_ts():
        return int(datetime.datetime.now(datetime.timezone.utc).timestamp())

    def senior_role_ids(guild_id):
        cfg = get_guild_config(guild_id) or {}
        raw = cfg.get("reviewer_role_ids") or ""
        return {int(x) for x in raw.split(",") if x.strip().isdigit()}

    def is_senior(member):
        if not isinstance(member, discord.Member):
            return False
        if member.guild_permissions.administrator or member.id == member.guild.owner_id:
            return True
        allowed = senior_role_ids(member.guild.id)
        return any(r.id in allowed for r in member.roles)

    def get_post_config(guild_id, post_key):
        cursor.execute(
            "SELECT manager_role_id, staff_role_id, questions_json FROM recruitment_config WHERE guild_id=? AND post_key=?",
            (guild_id, post_key)
        )
        row = cursor.fetchone()
        if not row:
            return None, None, list(DEFAULT_QUESTIONS[post_key])
        try:
            questions = json.loads(row[2] or "[]")
        except (TypeError, ValueError):
            questions = []
        return row[0], row[1], questions or list(DEFAULT_QUESTIONS[post_key])

    def save_post_config(guild_id, post_key, manager_role_id=None, staff_role_id=None):
        old_manager, old_staff, questions = get_post_config(guild_id, post_key)
        cursor.execute("""
            INSERT INTO recruitment_config
            (guild_id, post_key, manager_role_id, staff_role_id, questions_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, post_key) DO UPDATE SET
                manager_role_id=excluded.manager_role_id,
                staff_role_id=excluded.staff_role_id,
                questions_json=excluded.questions_json,
                updated_at=excluded.updated_at
        """, (guild_id, post_key,
              manager_role_id if manager_role_id is not None else old_manager,
              staff_role_id if staff_role_id is not None else old_staff,
              json.dumps(questions, ensure_ascii=False), now_ts()))
        db.commit()

    def can_manage_post(member, post_key):
        if is_senior(member):
            return True
        manager_id, _, _ = get_post_config(member.guild.id, post_key)
        return bool(manager_id and any(r.id == manager_id for r in member.roles))

    def can_view_dossier(member, post_key):
        return can_manage_post(member, post_key)

    async def ensure_grade_roles(guild, post_key):
        if post_key not in TEAM_CATEGORIES:
            return {}
        _, team_color = TEAM_CATEGORIES[post_key]
        result = {}
        for grade, label in GRADE_LABELS.items():
            role_name = f"{label} {POSTS[post_key][1]}"
            role = discord.utils.get(guild.roles, name=role_name)
            if role is None:
                role = await guild.create_role(
                    name=role_name, colour=discord.Colour(team_color),
                    reason="Création automatique des grades staff Chizuki"
                )
            result[grade] = role
        return result

    async def create_or_update_dossier_channel(guild, member, post_key, recruited_by, recruited_at, grade="debutant"):
        if post_key not in TEAM_CATEGORIES:
            return None
        category_name, _ = TEAM_CATEGORIES[post_key]
        category = discord.utils.get(guild.categories, name=category_name)
        if category is None:
            category = await guild.create_category(category_name, reason="Organisation des casiers staff")
        manager_id, _, _ = get_post_config(guild.id, post_key)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True),
        }
        manager_role = guild.get_role(manager_id) if manager_id else None
        if manager_role:
            overwrites[manager_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        for role_id in senior_role_ids(guild.id):
            senior_role = guild.get_role(role_id)
            if senior_role:
                overwrites[senior_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        cursor.execute("SELECT channel_id FROM staff_dossiers WHERE guild_id=? AND user_id=?", (guild.id, member.id))
        found = cursor.fetchone()
        channel = guild.get_channel(found[0]) if found and found[0] else None
        if channel is None:
            safe = re.sub(r"[^a-z0-9-]", "", member.name.lower().replace(" ", "-"))[:18] or "membre"
            channel = await guild.create_text_channel(
                f"casier-{safe}", category=category, overwrites=overwrites,
                topic=f"Casier staff privé de {member} ({member.id})"
            )
        else:
            await channel.edit(category=category, overwrites=overwrites)
        roles = await ensure_grade_roles(guild, post_key)
        grade_role = roles.get(grade)
        if grade_role and grade_role not in member.roles:
            await member.add_roles(grade_role, reason="Grade initial du casier staff")
        cursor.execute("UPDATE staff_dossiers SET channel_id=?, grade=? WHERE guild_id=? AND user_id=?",
                       (channel.id, grade, guild.id, member.id))
        db.commit()
        embed = discord.Embed(
            title=f"📁 CASIER STAFF · {member.display_name}",
            description=(f"**Membre :** {member.mention}\n**Poste :** {POSTS[post_key][1]}\n"
                         f"**Grade :** {GRADE_LABELS[grade]}\n**Recruté par :** <@{recruited_by}>\n"
                         f"**Entrée :** <t:{recruited_at}:F>"),
            colour=color
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Progression", value="Débutant → Confirmé → Aguerri", inline=False)
        embed.set_footer(text="千月 // CHIZUKI • Dossier confidentiel")
        await channel.send(embed=embed, view=StaffDossierView())
        return channel

    class StaffDossierView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="Proposer le grade suivant", emoji="⬆️", style=discord.ButtonStyle.primary, custom_id="chizuki:dossier:propose")
        async def propose(self, interaction, button):
            cursor.execute("SELECT post_key, grade, pending_grade FROM staff_dossiers WHERE guild_id=? AND channel_id=?",
                           (interaction.guild.id, interaction.channel_id))
            row = cursor.fetchone()
            if not row:
                return await interaction.response.send_message("Dossier introuvable.", ephemeral=True)
            post_key, grade, pending = row
            if not can_manage_post(interaction.user, post_key):
                return await interaction.response.send_message("Tu n'es pas responsable de cette équipe.", ephemeral=True)
            if pending:
                return await interaction.response.send_message("Une validation est déjà en attente.", ephemeral=True)
            next_index = GRADE_ORDER.index(grade) + 1
            if next_index >= len(GRADE_ORDER):
                return await interaction.response.send_message("Ce membre possède déjà le grade maximal.", ephemeral=True)
            next_grade = GRADE_ORDER[next_index]
            cursor.execute("UPDATE staff_dossiers SET pending_grade=? WHERE guild_id=? AND channel_id=?",
                           (next_grade, interaction.guild.id, interaction.channel_id))
            db.commit()
            await interaction.response.send_message(
                f"📨 Proposition : passer de **{GRADE_LABELS[grade]}** à **{GRADE_LABELS[next_grade]}**. Un Owner, Co-Owner ou responsable autorisé doit confirmer.",
                view=GradeApprovalView(),
            )

        @discord.ui.button(label="Proposer une rétrogradation", emoji="⬇️", style=discord.ButtonStyle.secondary, custom_id="chizuki:dossier:demote")
        async def demote(self, interaction, button):
            cursor.execute("SELECT post_key, grade, pending_grade FROM staff_dossiers WHERE guild_id=? AND channel_id=?",
                           (interaction.guild.id, interaction.channel_id))
            row = cursor.fetchone()
            if not row:
                return await interaction.response.send_message("Dossier introuvable.", ephemeral=True)
            post_key, grade, pending = row
            if not can_manage_post(interaction.user, post_key):
                return await interaction.response.send_message("Tu n'es pas responsable de cette équipe.", ephemeral=True)
            if pending:
                return await interaction.response.send_message("Une validation est déjà en attente.", ephemeral=True)
            previous_index = GRADE_ORDER.index(grade) - 1
            if previous_index < 0:
                return await interaction.response.send_message("Ce membre possède déjà le grade minimal.", ephemeral=True)
            new_grade = GRADE_ORDER[previous_index]
            cursor.execute("UPDATE staff_dossiers SET pending_grade=? WHERE guild_id=? AND channel_id=?",
                           (new_grade, interaction.guild.id, interaction.channel_id))
            db.commit()
            await interaction.response.send_message(
                f"📨 Proposition de rétrogradation : **{GRADE_LABELS[grade]}** → **{GRADE_LABELS[new_grade]}**. Un responsable autorisé doit confirmer.",
                view=GradeApprovalView(),
            )

    class GradeApprovalView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="Valider la promotion", emoji="✅", style=discord.ButtonStyle.success, custom_id="chizuki:dossier:approve")
        async def approve(self, interaction, button):
            cursor.execute("SELECT user_id, post_key, grade, pending_grade FROM staff_dossiers WHERE guild_id=? AND channel_id=?",
                           (interaction.guild.id, interaction.channel_id))
            row = cursor.fetchone()
            if not row:
                return await interaction.response.send_message("Dossier introuvable.", ephemeral=True)
            user_id, post_key, old_grade, new_grade = row
            if not new_grade or not can_manage_post(interaction.user, post_key):
                return await interaction.response.send_message("Aucune proposition valide ou permission insuffisante.", ephemeral=True)
            member = interaction.guild.get_member(user_id)
            if member is None:
                return await interaction.response.send_message("Membre introuvable sur le serveur.", ephemeral=True)
            roles = await ensure_grade_roles(interaction.guild, post_key)
            old_role, new_role = roles.get(old_grade), roles.get(new_grade)
            try:
                if old_role and old_role in member.roles:
                    await member.remove_roles(old_role, reason=f"Promotion validée par {interaction.user}")
                if new_role:
                    await member.add_roles(new_role, reason=f"Promotion validée par {interaction.user}")
            except discord.Forbidden:
                return await interaction.response.send_message("Chizuki ne peut pas modifier ces rôles. Vérifie sa permission et la hiérarchie.", ephemeral=True)
            cursor.execute("UPDATE staff_dossiers SET grade=?, pending_grade=NULL WHERE guild_id=? AND user_id=?",
                           (new_grade, interaction.guild.id, user_id))
            cursor.execute("INSERT INTO staff_dossier_history (guild_id,user_id,actor_id,action,created_at) VALUES (?,?,?,?,?)",
                           (interaction.guild.id, user_id, interaction.user.id, f"Promotion : {GRADE_LABELS[old_grade]} → {GRADE_LABELS[new_grade]}", now_ts()))
            db.commit()
            await interaction.response.edit_message(content=f"✅ Promotion validée pour {member.mention} : **{GRADE_LABELS[new_grade]}**.", view=None)

    def get_ticket(channel_id):
        cursor.execute(
            "SELECT guild_id, user_id, post_key, status, claimed_by FROM recruitment_tickets WHERE channel_id=?",
            (channel_id,)
        )
        return cursor.fetchone()

    class RecruitmentPostSelect(discord.ui.Select):
        def __init__(self):
            options = [discord.SelectOption(label=label, value=key, emoji=emoji)
                       for key, (emoji, label) in POSTS.items()]
            super().__init__(placeholder="Choisir le poste à configurer", options=options,
                             min_values=1, max_values=1)

        async def callback(self, interaction):
            if not is_senior(interaction.user):
                return await interaction.response.send_message("Réservé aux Owner et Co-Owner configurés.", ephemeral=True)
            key = self.values[0]
            await interaction.response.send_message(
                f"Configuration du poste **{POSTS[key][1]}** : sélectionne le rôle responsable puis le rôle attribué aux personnes acceptées.",
                view=PostRoleConfigView(key), ephemeral=True
            )

    class RecruitmentConfigView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=300)
            self.add_item(RecruitmentPostSelect())

    class PostRoleConfigView(discord.ui.View):
        def __init__(self, post_key):
            super().__init__(timeout=300)
            self.post_key = post_key
            self.add_item(ManagerRoleSelect(post_key))
            self.add_item(StaffRoleSelect(post_key))

    class ManagerRoleSelect(discord.ui.RoleSelect):
        def __init__(self, post_key):
            super().__init__(placeholder="Rôle responsable de ce recrutement", min_values=1, max_values=1)
            self.post_key = post_key

        async def callback(self, interaction):
            if not is_senior(interaction.user):
                return await interaction.response.send_message("Action réservée aux Owner et Co-Owner.", ephemeral=True)
            manager_id, staff_id, _ = get_post_config(interaction.guild.id, self.post_key)
            save_post_config(interaction.guild.id, self.post_key, manager_role_id=self.values[0].id)
            await interaction.response.send_message(
                f"Responsable du poste {POSTS[self.post_key][1]} : {self.values[0].mention}.", ephemeral=True
            )

    class StaffRoleSelect(discord.ui.RoleSelect):
        def __init__(self, post_key):
            super().__init__(placeholder="Rôle donné si la candidature est acceptée", min_values=1, max_values=1)
            self.post_key = post_key

        async def callback(self, interaction):
            if not is_senior(interaction.user):
                return await interaction.response.send_message("Action réservée aux Owner et Co-Owner.", ephemeral=True)
            save_post_config(interaction.guild.id, self.post_key, staff_role_id=self.values[0].id)
            await interaction.response.send_message(
                f"Rôle attribué après acceptation : {self.values[0].mention}.", ephemeral=True
            )

    class ApplicationModal(discord.ui.Modal):
        def __init__(self, post_key):
            self.post_key = post_key
            emoji, label = POSTS[post_key]
            super().__init__(title=f"Candidature · {label}")
            questions = DEFAULT_QUESTIONS[post_key]
            self.answers = []
            for question, required in questions:
                field = discord.ui.TextInput(
                    label=question[:45],
                    style=discord.TextStyle.paragraph,
                    required=required,
                    max_length=900,
                    placeholder="Ta réponse..."
                )
                self.answers.append((question, field))
                self.add_item(field)

        async def on_submit(self, interaction):
            guild = interaction.guild
            manager_id, staff_id, questions = get_post_config(guild.id, self.post_key)
            if not manager_id or not staff_id:
                return await interaction.response.send_message(
                    "Ce recrutement n'est pas encore configuré. Préviens un responsable.", ephemeral=True
                )
            cursor.execute(
                "SELECT channel_id FROM recruitment_tickets WHERE guild_id=? AND user_id=? AND status='open'",
                (guild.id, interaction.user.id)
            )
            if cursor.fetchone():
                return await interaction.response.send_message("Tu as déjà une candidature ouverte.", ephemeral=True)
            manager_role = guild.get_role(manager_id)
            staff_role = guild.get_role(staff_id)
            if not manager_role or not staff_role:
                return await interaction.response.send_message("Les rôles configurés sont introuvables. Préviens un administrateur.", ephemeral=True)
            category = discord.utils.get(guild.categories, name="📋 RECRUTEMENTS")
            if category is None:
                category = await guild.create_category("📋 RECRUTEMENTS")
            safe_name = re.sub(r"[^a-z0-9-]", "", interaction.user.name.lower().replace(" ", "-"))[:18] or "candidat"
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
                manager_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
                guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True),
            }
            for role_id in senior_role_ids(guild.id):
                role = guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
            channel = await guild.create_text_channel(
                f"recrutement-{safe_name}", category=category, overwrites=overwrites,
                topic=f"Candidature {POSTS[self.post_key][1]} de {interaction.user} ({interaction.user.id})"
            )
            cursor.execute(
                "INSERT INTO recruitment_tickets (channel_id,guild_id,user_id,post_key,status,created_at) VALUES (?,?,?,?,?,?)",
                (channel.id, guild.id, interaction.user.id, self.post_key, "open", now_ts())
            )
            db.commit()
            embed = discord.Embed(
                title=f"{POSTS[self.post_key][0]} Candidature · {POSTS[self.post_key][1]}",
                description=f"Candidat : {interaction.user.mention}\nResponsable : {manager_role.mention}\n\n**Réponses au questionnaire**",
                color=color
            )
            for question, field in self.answers:
                answer = field.value.strip() or "Non renseigné"
                embed.add_field(name=question, value=answer[:1000], inline=False)
            embed.set_footer(text="千月 // CHIZUKI • Recrutement")
            await channel.send(content=f"{interaction.user.mention} {manager_role.mention}", embed=embed, view=RecruitmentTicketView())
            await interaction.response.send_message(f"Ta candidature a été créée : {channel.mention}", ephemeral=True)

    class RecruitmentPanel(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="Modérateur", emoji="🛡️", style=discord.ButtonStyle.primary, row=0, custom_id="chizuki:recruit:apply:moderateur")
        async def moderator(self, interaction, button):
            await interaction.response.send_modal(ApplicationModal("moderateur"))

        @discord.ui.button(label="Helper", emoji="💬", style=discord.ButtonStyle.primary, row=0, custom_id="chizuki:recruit:apply:helper")
        async def helper(self, interaction, button):
            await interaction.response.send_modal(ApplicationModal("helper"))

        @discord.ui.button(label="Animateur", emoji="🎁", style=discord.ButtonStyle.primary, row=0, custom_id="chizuki:recruit:apply:animateur")
        async def animator(self, interaction, button):
            await interaction.response.send_modal(ApplicationModal("animateur"))

        @discord.ui.button(label="Content Creator", emoji="⭐", style=discord.ButtonStyle.primary, row=0, custom_id="chizuki:recruit:apply:creator")
        async def creator(self, interaction, button):
            await interaction.response.send_modal(ApplicationModal("creator"))

        @discord.ui.button(label="Gérer les recrutements", emoji="⚙️", style=discord.ButtonStyle.secondary, row=1, custom_id="chizuki:recruit:manage")
        async def manage(self, interaction, button):
            if not is_senior(interaction.user):
                return await interaction.response.send_message(
                    "Ce bouton est réservé aux Owner et Co-Owner configurés.", ephemeral=True
                )
            await interaction.response.send_message(
                "Choisis le poste dont tu veux configurer le responsable et le rôle attribué après acceptation.",
                view=RecruitmentConfigView(), ephemeral=True
            )

    class RecruitmentTicketView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        def ticket_access(self, interaction, row):
            if not row:
                return False
            return can_manage_post(interaction.user, row[2])

        @discord.ui.button(label="Prendre en charge", emoji="🙋", style=discord.ButtonStyle.primary, custom_id="chizuki:recruit:claim")
        async def claim(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or not self.ticket_access(interaction, row):
                return await interaction.response.send_message("Seul le responsable de ce poste, un Owner ou un Co-Owner peut prendre cette candidature.", ephemeral=True)
            if row[4] and row[4] != interaction.user.id:
                return await interaction.response.send_message(f"Déjà prise en charge par <@{row[4]}>.", ephemeral=True)
            cursor.execute("UPDATE recruitment_tickets SET claimed_by=? WHERE channel_id=?", (interaction.user.id, interaction.channel_id))
            db.commit()
            await interaction.response.send_message(f"🙋 Candidature prise en charge par {interaction.user.mention}.")

        @discord.ui.button(label="Accepter", emoji="✅", style=discord.ButtonStyle.success, custom_id="chizuki:recruit:accept")
        async def accept(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or not self.ticket_access(interaction, row):
                return await interaction.response.send_message("Tu n'es pas autorisé à accepter cette candidature.", ephemeral=True)
            guild_id, user_id, post_key, status, claimed_by = row
            if status != "open":
                return await interaction.response.send_message("Cette candidature a déjà été traitée.", ephemeral=True)
            manager_id, staff_id, _ = get_post_config(guild_id, post_key)
            member = interaction.guild.get_member(user_id)
            role = interaction.guild.get_role(staff_id) if staff_id else None
            if not member or not role:
                return await interaction.response.send_message("Membre ou rôle cible introuvable. Vérifie que le membre est toujours sur le serveur et que le rôle existe.", ephemeral=True)
            try:
                await member.add_roles(role, reason=f"Recrutement accepté par {interaction.user}")
            except discord.Forbidden:
                return await interaction.response.send_message("Je ne peux pas attribuer ce rôle. Vérifie la position du rôle de Chizuki et sa permission Gérer les rôles.", ephemeral=True)
            cursor.execute("""
                INSERT INTO staff_dossiers (guild_id,user_id,post_key,role_id,recruited_by,recruited_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(guild_id,user_id) DO UPDATE SET
                    post_key=excluded.post_key, role_id=excluded.role_id,
                    recruited_by=excluded.recruited_by, recruited_at=excluded.recruited_at
            """, (guild_id, user_id, post_key, role.id, interaction.user.id, now_ts()))
            cursor.execute("UPDATE recruitment_tickets SET status='accepted' WHERE channel_id=?", (interaction.channel_id,))
            cursor.execute("INSERT INTO staff_dossier_history (guild_id,user_id,actor_id,action,created_at) VALUES (?,?,?,?,?)",
                           (guild_id, user_id, interaction.user.id, "Recrutement accepté", now_ts()))
            db.commit()
            dossier_channel = None
            if post_key in TEAM_CATEGORIES:
                try:
                    dossier_channel = await create_or_update_dossier_channel(
                        interaction.guild, member, post_key, interaction.user.id, now_ts(), "debutant"
                    )
                except discord.Forbidden:
                    return await interaction.response.send_message(
                        "Candidature acceptée et rôle attribué, mais je n'ai pas pu créer le casier. Vérifie Gérer les salons et Gérer les rôles.", ephemeral=True
                    )
            destination = f"\n📁 Casier privé : {dossier_channel.mention}" if dossier_channel else ""
            await interaction.response.send_message(
                f"✅ Candidature acceptée ! {member.mention} reçoit {role.mention}. Le grade initial est **Débutant**.{destination}"
            )

        @discord.ui.button(label="Refuser", emoji="❌", style=discord.ButtonStyle.danger, custom_id="chizuki:recruit:refuse")
        async def refuse(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or not self.ticket_access(interaction, row):
                return await interaction.response.send_message("Tu n'es pas autorisé à refuser cette candidature.", ephemeral=True)
            if row[3] != "open":
                return await interaction.response.send_message("Cette candidature a déjà été traitée.", ephemeral=True)
            cursor.execute("UPDATE recruitment_tickets SET status='refused' WHERE channel_id=?", (interaction.channel_id,))
            db.commit()
            await interaction.response.send_message("❌ Candidature refusée.")

        @discord.ui.button(label="Fermer", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="chizuki:recruit:close")
        async def close(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or (interaction.user.id != row[1] and not self.ticket_access(interaction, row)):
                return await interaction.response.send_message("Seul le candidat ou le responsable autorisé peut fermer ce ticket.", ephemeral=True)
            await interaction.channel.set_permissions(interaction.guild.get_member(row[1]), send_messages=False, view_channel=True, read_message_history=True)
            cursor.execute("UPDATE recruitment_tickets SET status='closed' WHERE channel_id=?", (interaction.channel_id,))
            db.commit()
            await interaction.response.send_message(f"🔒 Ticket fermé par {interaction.user.mention}.")

        @discord.ui.button(label="Supprimer", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="chizuki:recruit:delete")
        async def delete(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or not self.ticket_access(interaction, row):
                return await interaction.response.send_message("Seul le responsable du poste, un Owner ou un Co-Owner peut supprimer ce ticket.", ephemeral=True)
            await interaction.response.send_message("Suppression du ticket dans 3 secondes.", ephemeral=True)
            import asyncio
            await asyncio.sleep(3)
            await interaction.channel.delete(reason=f"Candidature supprimée par {interaction.user}")

    bot.add_view(RecruitmentPanel())
    bot.add_view(RecruitmentTicketView())
    bot.add_view(StaffDossierView())
    bot.add_view(GradeApprovalView())

    @bot.tree.command(name="config-recrutement", description="Configurer les responsables et rôles des recrutements")
    @app_commands.guild_only()
    async def config_recrutement(interaction: discord.Interaction):
        if not is_senior(interaction.user):
            return await interaction.response.send_message("Commande réservée aux Owner et Co-Owner configurés.", ephemeral=True)
        await interaction.response.send_message("Choisis le poste à configurer. Tu pourras définir son responsable et le rôle attribué après acceptation.", view=RecruitmentConfigView(), ephemeral=True)

    @bot.tree.command(name="panel-recrutement", description="Publier le panneau de candidatures")
    @app_commands.guild_only()
    @app_commands.describe(salon="Salon où publier le panneau de recrutement")
    async def panel_recrutement(interaction: discord.Interaction, salon: discord.TextChannel):
        if not is_senior(interaction.user):
            return await interaction.response.send_message("Commande réservée aux Owner et Co-Owner configurés.", ephemeral=True)
        embed = discord.Embed(
            title="🛡️ Candidatures staff",
            description="Rejoins l'équipe du serveur !\nDépose ta candidature en sélectionnant le poste qui t'intéresse ci-dessous.",
            color=color
        )
        embed.add_field(
            name="Conditions",
            value=(
                "🔸 Avoir **15 ans minimum**\n"
                "🔸 Être sur le serveur depuis au moins **30 jours**\n"
                "🔸 Être au minimum **niveau 10**\n"
                "🔸 Être actif à l'écrit et en vocal\n"
                "🔸 Avoir un micro fonctionnel"
            ),
            inline=False
        )

        post_lines = []
        for key, (emoji, label) in POSTS.items():
            manager_id, staff_id, _ = get_post_config(interaction.guild.id, key)
            state = "🟢 Ouvert" if manager_id and staff_id else "⚙️ Configuration requise"
            post_lines.append(f"{emoji} **{label}** · {state}")

        embed.add_field(name="Postes", value="\n".join(post_lines), inline=False)
        embed.set_footer(text="千月 // CHIZUKI • Recrutement")

        # Envoyer la bannière séparément pour qu'elle apparaisse au-dessus du panneau.
        banner = discord.Embed()
        banner.set_image(url=RECRUITMENT_BANNER_URL)
        await salon.send(embed=banner)
        await salon.send(embed=embed, view=RecruitmentPanel())
        await interaction.response.send_message(f"Panneau de recrutement publié dans {salon.mention}.", ephemeral=True)

    @bot.tree.command(name="casier-staff", description="Consulter un casier du personnel autorisé")
    @app_commands.guild_only()
    @app_commands.describe(membre="Membre du staff dont tu veux consulter le casier")
    async def casier_staff(interaction: discord.Interaction, membre: discord.Member):
        cursor.execute("SELECT post_key, role_id, recruited_by, recruited_at, note FROM staff_dossiers WHERE guild_id=? AND user_id=?", (interaction.guild.id, membre.id))
        row = cursor.fetchone()
        if not row:
            return await interaction.response.send_message("Aucun casier staff trouvé pour ce membre.", ephemeral=True)
        post_key, role_id, recruited_by, recruited_at, note = row
        if not can_view_dossier(interaction.user, post_key):
            return await interaction.response.send_message("Tu n'as pas accès à ce casier.", ephemeral=True)
        cursor.execute("SELECT channel_id, grade FROM staff_dossiers WHERE guild_id=? AND user_id=?", (interaction.guild.id, membre.id))
        extra = cursor.fetchone()
        channel = interaction.guild.get_channel(extra[0]) if extra and extra[0] else None
        grade = GRADE_LABELS.get(extra[1], "Débutant") if extra else "Débutant"
        role = interaction.guild.get_role(role_id)
        embed = discord.Embed(title=f"📁 Casier staff · {membre.display_name}", color=color)
        embed.add_field(name="Poste", value=POSTS.get(post_key, ("👤", post_key))[1], inline=True)
        embed.add_field(name="Grade", value=grade, inline=True)
        embed.add_field(name="Rôle staff", value=role.mention if role else "Rôle introuvable", inline=True)
        embed.add_field(name="Recruté par", value=f"<@{recruited_by}>", inline=True)
        embed.add_field(name="Date d'entrée", value=f"<t:{recruited_at}:F>", inline=False)
        if note:
            embed.add_field(name="Note", value=note[:1000], inline=False)
        if channel:
            embed.add_field(name="Salon privé", value=channel.mention, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)