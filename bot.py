import discord
from discord.ext import commands, tasks
from discord import app_commands

import sqlite3
import os
import datetime
import asyncio
import re
import random

from tickets import setup_ticket_system

SUPPORT_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/support.png"
TICKET_LIMIT_PER_MEMBER = 2

TICKET_TYPES = {
    "support": ("⚙️", "Aide / Support"),
    "partenariat": ("🤝", "Partenariat"),
    "signalement": ("🚨", "Signalement"),
}

def setup_ticket_system(bot, db, cursor, staff_role_ids, color):
    """Enregistre le système de tickets séparé sur le bot existant."""

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL UNIQUE,
        user_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        claimed_by INTEGER,
        created_at INTEGER NOT NULL,
        closed_at INTEGER
    )
    """)
    db.commit()

    def is_staff(member):
        return (
            isinstance(member, discord.Member)
            and (
                member.guild_permissions.administrator
                or member.id == member.guild.owner_id
                or any(role.id in staff_role_ids for role in member.roles)
            )
        )

    def make_embed(title, description):
        return discord.Embed(title=title, description=description, color=color)

    def get_ticket(channel_id):
        cursor.execute("""
            SELECT ticket_id, guild_id, user_id, category, status, claimed_by
            FROM tickets WHERE channel_id = ?
        """, (channel_id,))
        return cursor.fetchone()

    class TicketForm(discord.ui.Modal):
        def __init__(self, ticket_type):
            self.ticket_type = ticket_type
            _, label = TICKET_TYPES[ticket_type]
            super().__init__(title=f"Créer un ticket · {label}")

            self.subject = discord.ui.TextInput(
                label="Sujet de la demande",
                placeholder="Résume ta demande en quelques mots",
                max_length=100,
                required=True
            )
            self.details = discord.ui.TextInput(
                label="Description détaillée",
                placeholder="Explique clairement ta demande...",
                style=discord.TextStyle.paragraph,
                max_length=1500,
                required=True
            )
            self.evidence = discord.ui.TextInput(
                label="Preuves / liens (facultatif)",
                placeholder="Ajoute des liens si tu en as",
                style=discord.TextStyle.paragraph,
                max_length=700,
                required=False
            )
            self.add_item(self.subject)
            self.add_item(self.details)
            self.add_item(self.evidence)

        async def on_submit(self, interaction):
            guild = interaction.guild
            if guild is None:
                return await interaction.response.send_message(
                    "Ce formulaire doit être utilisé sur le serveur.", ephemeral=True
                )

            cursor.execute("""
                SELECT COUNT(*) FROM tickets
                WHERE guild_id = ? AND user_id = ? AND status = 'open'
            """, (guild.id, interaction.user.id))
            if cursor.fetchone()[0] >= TICKET_LIMIT_PER_MEMBER:
                return await interaction.response.send_message(
                    f"Tu as déjà {TICKET_LIMIT_PER_MEMBER} tickets ouverts.",
                    ephemeral=True
                )

            await interaction.response.defer(ephemeral=True)

            # Catégorie dédiée créée automatiquement si elle n'existe pas.
            category = discord.utils.get(guild.categories, name="🎫 SUPPORT ・ TICKETS")
            if category is None:
                try:
                    category = await guild.create_category("🎫 SUPPORT ・ TICKETS")
                except discord.Forbidden:
                    return await interaction.followup.send(
                        "Chizuki n'a pas la permission de créer une catégorie.",
                        ephemeral=True
                    )

            bot_member = guild.me
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True,
                    read_message_history=True, attach_files=True,
                    embed_links=True
                ),
            }
            if bot_member:
                overwrites[bot_member] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True,
                    read_message_history=True, manage_channels=True,
                    manage_messages=True
                )

            # Staff : lecture autorisée, écriture interdite avant prise en charge.
            for role_id in staff_role_ids:
                role = guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        view_channel=True, send_messages=False,
                        read_message_history=True, attach_files=False,
                        embed_links=False
                    )

            safe_name = re.sub(r"[^a-z0-9-]", "-", interaction.user.name.lower())
            safe_name = re.sub(r"-+", "-", safe_name).strip("-")[:24] or "membre"
            emoji, _ = TICKET_TYPES[self.ticket_type]
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H%M")
            channel = None

            try:
                channel = await guild.create_text_channel(
                    name=f"{emoji}-{self.ticket_type}-{safe_name}-{stamp}",
                    category=category,
                    overwrites=overwrites,
                    topic=f"Ticket {self.ticket_type} | Auteur: {interaction.user.id}"
                )

                created_at = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
                cursor.execute("""
                    INSERT INTO tickets
                    (guild_id, channel_id, user_id, category, status, created_at)
                    VALUES (?, ?, ?, ?, 'open', ?)
                """, (guild.id, channel.id, interaction.user.id,
                      self.ticket_type, created_at))
                db.commit()
                ticket_id = cursor.lastrowid

                banner = discord.Embed(color=color)
                banner.set_image(url=SUPPORT_BANNER_URL)

                info = make_embed(
                    f"{emoji} {TICKET_TYPES[self.ticket_type][1]} · Ticket #{ticket_id}",
                    "Ta demande a bien été créée. Un membre du staff pourra la prendre en charge."
                )
                info.add_field(name="Membre", value=interaction.user.mention, inline=True)
                info.add_field(name="Sujet", value=self.subject.value, inline=True)
                info.add_field(name="Description", value=self.details.value, inline=False)
                info.add_field(
                    name="Preuves / liens",
                    value=self.evidence.value.strip() or "Aucune preuve fournie.",
                    inline=False
                )
                info.add_field(name="Statut", value="🟠 En attente de prise en charge", inline=False)
                info.set_footer(text="千月 // CHIZUKI • Support")

                await channel.send(
                    content=interaction.user.mention,
                    embeds=[banner, info],
                    view=TicketControls()
                )
                await interaction.followup.send(
                    f"Ton ticket a été créé : {channel.mention}", ephemeral=True
                )

            except discord.Forbidden:
                if channel:
                    try:
                        await channel.delete(reason="Échec de création du ticket")
                    except discord.HTTPException:
                        pass
                await interaction.followup.send(
                    "Chizuki n'a pas les permissions nécessaires. Vérifie Gérer les salons.",
                    ephemeral=True
                )
            except Exception:
                if channel:
                    try:
                        await channel.delete(reason="Erreur pendant la création du ticket")
                    except discord.HTTPException:
                        pass
                raise

    class TicketPanel(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Aide / Support", emoji="⚙️",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:support"
        )
        async def support(self, interaction, button):
            await interaction.response.send_modal(TicketForm("support"))

        @discord.ui.button(
            label="Partenariat", emoji="🤝",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:partenariat"
        )
        async def partnership(self, interaction, button):
            await interaction.response.send_modal(TicketForm("partenariat"))

        @discord.ui.button(
            label="Signalement", emoji="🚨",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:new:signalement"
        )
        async def report(self, interaction, button):
            await interaction.response.send_modal(TicketForm("signalement"))

    class TicketControls(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Prendre en charge", emoji="🙋",
            style=discord.ButtonStyle.success,
            custom_id="chizuki:tickets:claim"
        )
        async def claim(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row or row[4] != "open":
                return await interaction.response.send_message(
                    "Ce ticket n'est pas ouvert.", ephemeral=True
                )
            if row[5] and row[5] != interaction.user.id:
                return await interaction.response.send_message(
                    f"Déjà pris en charge par <@{row[5]}>.", ephemeral=True
                )

            await interaction.channel.set_permissions(
                interaction.user,
                view_channel=True, send_messages=True,
                read_message_history=True, attach_files=True,
                embed_links=True
            )
            cursor.execute(
                "UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
                (interaction.user.id, interaction.channel_id)
            )
            db.commit()
            await interaction.response.send_message(
                f"🙋 Ticket pris en charge par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Libérer", emoji="↩️",
            style=discord.ButtonStyle.secondary,
            custom_id="chizuki:tickets:release"
        )
        async def release(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row:
                return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
            if row[5] != interaction.user.id and not interaction.user.guild_permissions.administrator:
                return await interaction.response.send_message(
                    "Seul le responsable ou un administrateur peut libérer ce ticket.",
                    ephemeral=True
                )

            # Retire le droit individuel d'écriture du responsable.
            await interaction.channel.set_permissions(interaction.user, overwrite=None)
            cursor.execute(
                "UPDATE tickets SET claimed_by = NULL WHERE channel_id = ?",
                (interaction.channel_id,)
            )
            db.commit()
            await interaction.response.send_message(
                "Le ticket est de nouveau en attente. Le staff ne peut plus y écrire."
            )

        @discord.ui.button(
            label="Fermer", emoji="🔒",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:close"
        )
        async def close(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or row[4] != "open":
                return await interaction.response.send_message(
                    "Ticket déjà fermé ou introuvable.", ephemeral=True
                )
            if interaction.user.id != row[2] and not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Seul l'auteur ou le staff peut fermer ce ticket.", ephemeral=True
                )

            cursor.execute("""
                UPDATE tickets SET status = 'closed', closed_at = ?
                WHERE channel_id = ?
            """, (int(datetime.datetime.now(datetime.timezone.utc).timestamp()),
                  interaction.channel_id))
            db.commit()

            member = interaction.guild.get_member(row[2])
            if member:
                await interaction.channel.set_permissions(
                    member, view_channel=True, send_messages=False,
                    read_message_history=True
                )
            await interaction.response.send_message(
                f"🔒 Ticket fermé par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Supprimer", emoji="🗑️",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:delete"
        )
        async def delete(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row:
                return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
            await interaction.response.send_message(
                "Suppression du salon dans 3 secondes.", ephemeral=True
            )
            await asyncio.sleep(3)
            await interaction.channel.delete(reason=f"Ticket supprimé par {interaction.user}")

    # Enregistre les vues persistantes au chargement du module.
    bot.add_view(TicketPanel())
    bot.add_view(TicketControls())

    @bot.tree.command(
        name="panel-tickets",
        description="Installer ou actualiser le panneau de tickets"
    )
    async def panel_tickets(interaction: discord.Interaction):
        if interaction.guild is None or interaction.channel is None:
            return await interaction.response.send_message(
                "Commande utilisable uniquement sur le serveur.", ephemeral=True
            )
        if not is_staff(interaction.user):
            return await interaction.response.send_message(
                "Installation réservée au staff.", ephemeral=True
            )

        embed = make_embed(
            "🛡️ Signalement & aide",
            "Choisis une catégorie. Un formulaire s'ouvrira avant la création de ton salon privé.\n\n"
            "⚙️ **Aide / Support**\nUne question ou un problème.\n\n"
            "🤝 **Partenariat**\nProposer un partenariat.\n\n"
            "🚨 **Signalement**\nSignaler un membre ou un comportement.\n\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        embed.set_footer(text=f"{TICKET_LIMIT_PER_MEMBER} tickets ouverts maximum par membre")
        banner = discord.Embed(color=color)
        banner.set_image(url=SUPPORT_BANNER_URL)

        await interaction.response.defer(ephemeral=True)
        cursor.execute("""
            SELECT channel_id, message_id FROM permanent_panels
            WHERE panel_name = 'tickets'
        """)
        saved = cursor.fetchone()
        message = None
        if saved and saved[0] == interaction.channel.id:
            try:
                message = await interaction.channel.fetch_message(saved[1])
                await message.edit(embeds=[banner, embed], view=TicketPanel())
            except discord.NotFound:
                message = None

        if message is None:
            message = await interaction.channel.send(
                embeds=[banner, embed], view=TicketPanel()
            )

        cursor.execute("""
            INSERT OR REPLACE INTO permanent_panels
            (panel_name, channel_id, message_id) VALUES ('tickets', ?, ?)
        """, (interaction.channel.id, message.id))
        db.commit()
        await interaction.followup.send(
            "Panneau de tickets installé ou actualisé.", ephemeral=True
        )

    return panel_tickets
# ==========================================
# 千月 // CHIZUKI
# CONFIGURATION
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("Token Discord introuvable !")

COLOR = discord.Color.from_rgb(220, 40, 65)

# Identifiants de ton serveur
TEMP_VOICE_CHANNEL_ID = 1582134278685335724
TEMP_CATEGORY_ID = 1540038733099966474

# ==========================================
# BASE DE DONNEES
# ==========================================

db = sqlite3.connect("chizuki.db")
cursor = db.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,
    messages INTEGER DEFAULT 0
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS temp_voice_channels (
    channel_id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL
)
""")

# Panneaux persistants : la table doit exister avant on_ready().
cursor.execute("""
CREATE TABLE IF NOT EXISTS permanent_panels (
    panel_name TEXT PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL
)
""")

db.commit()

temp_channels = {}
mute_tasks = {}
persistent_view_registered = False

# Configuration XP : laisse None si tu ne souhaites pas d'annonces de niveau.
LEVEL_CHANNEL_ID = None  # Remplace par l'ID du salon d'annonces XP.
LEVEL_ROLES = {}         # Exemple : {5: 123456789012345678}

# Configuration AFK : le déplacement automatique reste désactivé tant que
# l'ID du salon AFK n'est pas renseigné.
AFK_CHANNEL_ID = None    # Remplace par l'ID du salon vocal AFK.
AFK_MUTE_DELAY = 600     # 10 minutes.


def get_profile(user_id):
    cursor.execute(
        "SELECT xp, level, messages FROM profiles WHERE user_id = ?",
        (user_id,)
    )

    result = cursor.fetchone()

    if result is None:
        cursor.execute(
            "INSERT INTO profiles (user_id) VALUES (?)",
            (user_id,)
        )
        db.commit()
        return 0, 1, 0

    return result


# ==========================================
# CONFIGURATION DU BOT
# ==========================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)


# ==========================================
# DEMARRAGE
# ==========================================

@bot.event
async def on_ready():
    global persistent_view_registered

    print("--------------------------------")
    print(f"千月 // Chizuki connectée : {bot.user}")
    print("--------------------------------")

    # Récupération des vocaux après redémarrage
    cursor.execute(
        "SELECT channel_id, owner_id FROM temp_voice_channels"
    )

    temp_channels.clear()
    temp_channels.update(dict(cursor.fetchall()))

    # Enregistrement des panneaux persistants
    if not persistent_view_registered:
        bot.add_view(VoicePanel())
        bot.add_view(SanctionPanelView())
        bot.add_view(SanctionReviewView())

        persistent_view_registered = True

    # Récupération du panneau permanent des sanctions
    cursor.execute("""
        SELECT channel_id, message_id
        FROM permanent_panels
        WHERE panel_name = ?
    """, ("sanctions",))

    panel_data = cursor.fetchone()

    if panel_data:
        channel_id, message_id = panel_data
        channel = bot.get_channel(channel_id)

        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except discord.HTTPException:
                channel = None

        if channel:
            try:
                await channel.fetch_message(message_id)
                print("Panneau des sanctions récupéré.")
            except discord.NotFound:
                print("Ancien panneau introuvable. Utilise /panel-sanctions pour le réinstaller.")
            except discord.HTTPException as error:
                print(f"Erreur récupération panneau : {error}")

    if not check_temporary_bans.is_running():
        check_temporary_bans.start()

    try:
        synced = await bot.tree.sync()
        print(f"{len(synced)} commandes synchronisées.")
        print(f"{len(temp_channels)} vocaux temporaires récupérés.")
        print("Panneaux persistants enregistrés.")

    except Exception as error:
        print(f"Erreur de synchronisation : {error}")
# ==========================================
# SYSTEME XP & NIVEAUX
# ==========================================

@bot.event
async def on_message(message):

    # Ignorer les bots et les messages privés
    if message.author.bot or message.guild is None:
        return

    user_id = message.author.id

    # Récupération du profil
    xp, level, messages = get_profile(user_id)

    # Gain d'XP aléatoire
    xp += random.randint(5, 15)
    messages += 1

    # Salon des annonces de niveaux
    level_channel = (
        message.guild.get_channel(LEVEL_CHANNEL_ID)
        if LEVEL_CHANNEL_ID is not None
        else None
    )

    # ==========================================
    # GESTION DES PASSAGES DE NIVEAUX
    # ==========================================

    while xp >= level * 100:

        xp -= level * 100
        level += 1

        # ======================================
        # ATTRIBUTION DES ROLES SPECIAUX
        # ======================================

        reward_role = None

        if level in LEVEL_ROLES:

            role_id = LEVEL_ROLES[level]
            reward_role = message.guild.get_role(role_id)

            if reward_role:

                try:
                    await message.author.add_roles(
                        reward_role,
                        reason=f"Récompense du niveau {level}"
                    )

                    print(
                        f"[XP] {message.author} a obtenu "
                        f"le rôle {reward_role.name}."
                    )

                except discord.Forbidden:
                    print(
                        "[XP] Impossible d'attribuer le rôle. "
                        "Vérifie les permissions et la hiérarchie."
                    )

                except discord.HTTPException as error:
                    print(f"[XP] Erreur de rôle : {error}")

            else:
                print(f"[XP] Rôle introuvable : {role_id}")

        # ======================================
        # ANNONCE DU NOUVEAU NIVEAU
        # ======================================

        if level_channel:

            embed = discord.Embed(
                title="🌸 NOUVEAU NIVEAU !",
                description=(
                    f"Félicitations {message.author.mention} !\n\n"
                    f"Tu viens de passer au **niveau {level}** !\n\n"
                    "Continue ton aventure avec Chizuki !"
                ),
                color=COLOR
            )

            embed.set_thumbnail(
                url=message.author.display_avatar.url
            )

            # Afficher la récompense obtenue
            if reward_role:

                embed.add_field(
                    name="🎁 Récompense débloquée",
                    value=f"Tu obtiens le rôle {reward_role.mention} !",
                    inline=False
                )

            embed.set_footer(
                text="千月 // CHIZUKI • Système XP"
            )

            try:
                await level_channel.send(embed=embed)

            except discord.Forbidden:
                print("[XP] Impossible d'envoyer l'annonce.")

            except discord.HTTPException as error:
                print(f"[XP] Erreur d'annonce : {error}")

    # ==========================================
    # SAUVEGARDE DES DONNEES
    # ==========================================

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?, messages = ?
        WHERE user_id = ?
    """, (xp, level, messages, user_id))

    db.commit()

    # Conservation des commandes du bot
    await bot.process_commands(message)


# ==========================================
# COMMANDE HELP
# ==========================================

@bot.tree.command(
    name="help",
    description="Afficher les commandes de Chizuki"
)
async def help_command(interaction: discord.Interaction):

    embed = discord.Embed(
        title="千月 // CHIZUKI",
        description="Bienvenue dans mon univers.",
        color=COLOR
    )

    embed.add_field(
        name="🌸 Général",
        value=(
            "`/ping` Vérifier le fonctionnement\n"
            "`/profil` Voir son profil\n"
            "`/leaderboard` Classement XP"
        ),
        inline=False
    )

    embed.add_field(
        name="🛠️ Administration",
        value="`/addxp` Ajouter de l'XP",
        inline=False
    )

    embed.add_field(
        name="⚖️ Sanctions",
        value=(
            "`/demande-sanction` Envoyer une demande de sanction\n"
            "`/sanctions` Consulter le dossier d'un membre"
        ),
        inline=False
    )

    embed.add_field(
        name="🔊 Vocaux",
        value="Rejoins `Créer ta voc` pour créer ton salon personnel.",
        inline=False
    )

    embed.set_footer(text="千月 // Chizuki")

    await interaction.response.send_message(
        embed=embed,
        ephemeral=True
    )

# ==========================================
# COMMANDE PING
# ==========================================

@bot.tree.command(
    name="ping",
    description="Vérifier si Chizuki fonctionne"
)
async def ping(interaction: discord.Interaction):

    latency = round(bot.latency * 1000)

    await interaction.response.send_message(
        f"🖤 Chizuki est en ligne ! Ping : `{latency} ms`"
    )


# ==========================================
# COMMANDE PROFIL
# ==========================================

@bot.tree.command(
    name="profil",
    description="Afficher son profil"
)
async def profil(interaction: discord.Interaction):

    user = interaction.user
    xp, level, messages = get_profile(user.id)

    embed = discord.Embed(
        title=f"Profil de {user.display_name}",
        color=COLOR
    )

    embed.set_thumbnail(url=user.display_avatar.url)

    embed.add_field(
        name="⭐ Niveau",
        value=str(level),
        inline=True
    )

    embed.add_field(
        name="✨ XP",
        value=f"{xp}/{level * 100}",
        inline=True
    )

    embed.add_field(
        name="💬 Messages",
        value=str(messages),
        inline=True
    )

    embed.set_footer(text="千月 // Chizuki")

    await interaction.response.send_message(embed=embed)


# ==========================================
# LEADERBOARD
# ==========================================

@bot.tree.command(
    name="leaderboard",
    description="Afficher le classement des membres"
)
async def leaderboard(interaction: discord.Interaction):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT user_id, level, xp
        FROM profiles
        ORDER BY level DESC, xp DESC
        LIMIT 10
    """)

    results = cursor.fetchall()

    embed = discord.Embed(
        title="🏆 Classement de Chizuki",
        color=COLOR
    )

    if not results:
        embed.description = "Aucun membre classé pour le moment."

    else:
        lines = []

        for position, (user_id, level, xp) in enumerate(results, start=1):

            member = interaction.guild.get_member(user_id)

            name = (
                member.display_name
                if member
                else f"Utilisateur {user_id}"
            )

            lines.append(
                f"**{position}.** {name} | Niveau {level} | {xp} XP"
            )

        embed.description = "\n".join(lines)

    await interaction.response.send_message(embed=embed)


# ==========================================
# COMMANDE ADMIN : AJOUTER XP
# ==========================================

@bot.tree.command(
    name="addxp",
    description="Ajouter de l'XP à un membre"
)
@app_commands.checks.has_permissions(administrator=True)
async def addxp(
    interaction: discord.Interaction,
    membre: discord.Member,
    montant: app_commands.Range[int, 1, 100000]
):

    xp, level, messages = get_profile(membre.id)

    xp += montant

    while xp >= level * 100:
        xp -= level * 100
        level += 1

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?
        WHERE user_id = ?
    """, (xp, level, membre.id))

    db.commit()

    await interaction.response.send_message(
        f"✨ {montant} XP ajoutés à {membre.mention} !"
    )


@addxp.error
async def addxp_error(interaction, error):

    if isinstance(error, app_commands.MissingPermissions):
        message = "❌ Tu n'as pas la permission d'utiliser cette commande."

    else:
        message = "Une erreur est survenue."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# ==========================================
# MODALES DES VOCAUX
# ==========================================

class RenameModal(discord.ui.Modal, title="Renommer ton vocal"):

    new_name = discord.ui.TextInput(
        label="Nouveau nom",
        placeholder="Mon salon vocal",
        max_length=90
    )

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        await channel.edit(name=self.new_name.value)

        await interaction.response.send_message(
            "✏️ Nom du vocal modifié !",
            ephemeral=True
        )


class LimitModal(discord.ui.Modal, title="Modifier la limite"):

    limit = discord.ui.TextInput(
        label="Nombre de membres (0 = illimité)",
        placeholder="0",
        max_length=2
    )

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        try:
            number = int(self.limit.value)

            if number < 0 or number > 99:
                raise ValueError

        except ValueError:
            return await interaction.response.send_message(
                "Entre un nombre entre 0 et 99.",
                ephemeral=True
            )

        await channel.edit(user_limit=number)

        await interaction.response.send_message(
            f"👥 Limite modifiée : {'illimitée' if number == 0 else number}",
            ephemeral=True
        )


class MemberActionModal(discord.ui.Modal):

    member_id = discord.ui.TextInput(
        label="Identifiant Discord du membre",
        placeholder="123456789012345678",
        max_length=20
    )

    def __init__(self, action):
        super().__init__(title="Gestion des membres")
        self.action = action

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        try:
            target_id = int(self.member_id.value)
            member = interaction.guild.get_member(target_id)

            if member is None:
                member = await interaction.guild.fetch_member(target_id)

        except (ValueError, discord.NotFound):
            return await interaction.response.send_message(
                "Membre introuvable. Vérifie son identifiant.",
                ephemeral=True
            )

        if member.id == interaction.user.id:
            return await interaction.response.send_message(
                "Tu ne peux pas effectuer cette action sur toi-même.",
                ephemeral=True
            )

        if self.action == "expel":

            if member.voice and member.voice.channel == channel:
                await member.move_to(None)
                message = "👢 Membre expulsé du vocal."
            else:
                message = "Ce membre n'est pas dans ton vocal."

        elif self.action == "ban":

            overwrite = channel.overwrites_for(member)
            overwrite.connect = False

            await channel.set_permissions(
                member,
                overwrite=overwrite
            )

            if member.voice and member.voice.channel == channel:
                await member.move_to(None)

            message = "🔨 Membre bloqué dans ton vocal."

        else:

            overwrite = channel.overwrites_for(member)
            overwrite.connect = None

            if overwrite.is_empty():
                await channel.set_permissions(member, overwrite=None)
            else:
                await channel.set_permissions(
                    member,
                    overwrite=overwrite
                )

            message = "🔓 Blocage retiré."

        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# ==========================================
# PANNEAU DE GESTION DES VOCAUX
# ==========================================

class VoicePanel(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    async def owner_check(self, interaction):

        owner_id = temp_channels.get(interaction.channel.id)

        if owner_id != interaction.user.id:
            await interaction.response.send_message(
                "❌ Seul le propriétaire peut utiliser ce panneau.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Renommer",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:rename"
    )
    async def rename(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(RenameModal())

    @discord.ui.button(
        label="Limite",
        emoji="👥",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:limit"
    )
    async def limit(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(LimitModal())

    @discord.ui.button(
        label="Expulser",
        emoji="👢",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:expel"
    )
    async def expel(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("expel")
            )

    @discord.ui.button(
        label="Bannir",
        emoji="🔨",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:ban"
    )
    async def ban(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("ban")
            )

    @discord.ui.button(
        label="Débannir",
        emoji="🔓",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:unban"
    )
    async def unban(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("unban")
            )

    @discord.ui.button(
        label="Verrouiller",
        emoji="🔒",
        style=discord.ButtonStyle.secondary,
        custom_id="chizuki:lock"
    )
    async def lock(self, interaction, button):

        if not await self.owner_check(interaction):
            return

        channel = interaction.channel
        everyone = interaction.guild.default_role

        overwrite = channel.overwrites_for(everyone)
        overwrite.connect = False

        await channel.set_permissions(
            everyone,
            overwrite=overwrite
        )

        owner = interaction.user
        owner_overwrite = channel.overwrites_for(owner)
        owner_overwrite.connect = True

        await channel.set_permissions(
            owner,
            overwrite=owner_overwrite
        )

        await interaction.response.send_message(
            "🔒 Vocal verrouillé !",
            ephemeral=True
        )

    @discord.ui.button(
        label="Déverrouiller",
        emoji="🔓",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:unlock"
    )
    async def unlock(self, interaction, button):

        if not await self.owner_check(interaction):
            return

        channel = interaction.channel
        everyone = interaction.guild.default_role

        overwrite = channel.overwrites_for(everyone)
        overwrite.connect = None

        if overwrite.is_empty():
            await channel.set_permissions(everyone, overwrite=None)
        else:
            await channel.set_permissions(
                everyone,
                overwrite=overwrite
            )

        owner_overwrite = channel.overwrites_for(interaction.user)
        owner_overwrite.connect = None

        if owner_overwrite.is_empty():
            await channel.set_permissions(
                interaction.user,
                overwrite=None
            )
        else:
            await channel.set_permissions(
                interaction.user,
                overwrite=owner_overwrite
            )

        await interaction.response.send_message(
            "🔓 Vocal déverrouillé !",
            ephemeral=True
        )


# ==========================================
# CREATION AUTOMATIQUE DES VOCAUX + AFK
# ==========================================

async def move_to_afk(member):
    current_task = asyncio.current_task()

    try:
        await asyncio.sleep(AFK_MUTE_DELAY)

        # Vérifie que le membre est toujours dans un vocal
        # et qu'il est toujours en mute personnel.
        if (
            AFK_CHANNEL_ID is None
            or not member.voice
            or member.voice.channel is None
            or not member.voice.self_mute
        ):
            return

        # Ne pas déplacer quelqu'un déjà dans le salon AFK.
        if member.voice.channel.id == AFK_CHANNEL_ID:
            return

        afk_channel = member.guild.get_channel(AFK_CHANNEL_ID)

        if not isinstance(afk_channel, discord.VoiceChannel):
            print("Erreur : salon AFK introuvable.")
            return

        # Retire le timer avant le déplacement.
        if mute_tasks.get(member.id) is current_task:
            mute_tasks.pop(member.id, None)

        await member.move_to(
            afk_channel,
            reason="Mute personnel depuis plus de 10 minutes"
        )

        print(f"{member} déplacé dans le salon AFK.")

    except asyncio.CancelledError:
        pass

    except discord.Forbidden:
        print("Chizuki n'a pas la permission de déplacer ce membre.")

    except discord.HTTPException as error:
        print(f"Erreur AFK : {error}")

    finally:
        if mute_tasks.get(member.id) is current_task:
            mute_tasks.pop(member.id, None)


@bot.event
async def on_voice_state_update(member, before, after):

    print(
        f"[VOICE EVENT] {member} | "
        f"Avant : {before.channel} | "
        f"Après : {after.channel}"
    )

    if member.bot:
        return

    # ==========================================
    # SYSTEME AFK : MUTE PERSONNEL 10 MINUTES
    # ==========================================

    # Si le membre change de vocal ou désactive son mute,
    # on annule son ancien compte à rebours.
    if before.channel != after.channel or not after.self_mute:

        old_task = mute_tasks.pop(member.id, None)

        if old_task:
            old_task.cancel()

    # Si le membre est toujours mute personnellement,
    # on démarre un nouveau compte à rebours.
    if (
        after.channel
        and after.self_mute
        and AFK_CHANNEL_ID is not None
        and after.channel.id != AFK_CHANNEL_ID
        and member.id not in mute_tasks
    ):
        mute_tasks[member.id] = asyncio.create_task(
            move_to_afk(member)
        )

        print(f"Compte à rebours AFK lancé pour {member}.")

    # ==========================================
    # CREATION AUTOMATIQUE DES VOCAUX
    # ==========================================

    # Le membre rejoint le salon de création
    if after.channel and after.channel.id == TEMP_VOICE_CHANNEL_ID:

        category = member.guild.get_channel(TEMP_CATEGORY_ID)

        if not isinstance(category, discord.CategoryChannel):
            print("Erreur : catégorie des vocaux introuvable.")
            return

        channel = None

        try:
            channel = await member.guild.create_voice_channel(
                name=f"🔊・Vocal de {member.display_name}",
                category=category,
                user_limit=0
            )

            temp_channels[channel.id] = member.id

            cursor.execute("""
                INSERT OR REPLACE INTO temp_voice_channels
                (channel_id, owner_id)
                VALUES (?, ?)
            """, (channel.id, member.id))

            db.commit()

            await member.move_to(channel)

            embed = discord.Embed(
                title="千月 // CHIZUKI",
                description=(
                    f"Bienvenue dans ton vocal personnel, {member.mention} !\n\n"
                    "Utilise les boutons ci-dessous pour gérer ton salon.\n\n"
                    "✏️ Renommer\n"
                    "👥 Modifier la limite\n"
                    "👢 Expulser un membre\n"
                    "🔨 Bannir un membre\n"
                    "🔓 Débannir un membre\n"
                    "🔒 Verrouiller / déverrouiller"
                ),
                color=COLOR
            )

            embed.set_footer(
                text="Chizuki • Vocaux temporaires"
            )

            await channel.send(
                embed=embed,
                view=VoicePanel()
            )

            print(f"Vocal créé : {channel.name}")

        except discord.Forbidden:
            print("Chizuki n'a pas les permissions nécessaires.")

            if channel:
                temp_channels.pop(channel.id, None)

                cursor.execute(
                    "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                    (channel.id,)
                )
                db.commit()

                await channel.delete()

        except discord.HTTPException as error:
            print(f"Erreur de création du vocal : {error}")

            if channel:
                temp_channels.pop(channel.id, None)

                cursor.execute(
                    "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                    (channel.id,)
                )
                db.commit()

                await channel.delete()

    # ==========================================
    # SUPPRESSION DES VOCAUX VIDES
    # ==========================================

    if before.channel and before.channel.id in temp_channels:

        old_channel = before.channel

        if len(old_channel.members) == 0:

            temp_channels.pop(old_channel.id, None)

            cursor.execute(
                "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                (old_channel.id,)
            )

            db.commit()

            try:
                await old_channel.delete(
                    reason="Vocal temporaire vide"
                )

                print(f"Vocal supprimé : {old_channel.name}")

            except discord.NotFound:
                pass

            except discord.Forbidden:
                print("Impossible de supprimer le vocal.")

# ==========================================
# ARRIVÉES ET DÉPARTS
# ==========================================

ARRIVAL_CHANNEL_ID = 1540031920015155240
DEPARTURE_CHANNEL_ID = 1540032204652941322


@bot.event
async def on_member_join(member):

    channel = member.guild.get_channel(ARRIVAL_CHANNEL_ID)

    if channel is None:
        return

    embed = discord.Embed(
        title="🌸 Bienvenue sur Chizuki !",
        description=(
            f"Bienvenue {member.mention} ! 💗\n\n"
            "Nous sommes ravis de t'accueillir parmi nous !"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(
        text=f"Nous sommes maintenant {member.guild.member_count} membres !"
    )

    await channel.send(embed=embed)


@bot.event
async def on_member_remove(member):

    channel = member.guild.get_channel(DEPARTURE_CHANNEL_ID)

    if channel is None:
        return

    embed = discord.Embed(
        title="🍂 Un membre nous quitte...",
        description=(
            f"**{member.name}** vient de quitter le serveur.\n\n"
            "Nous espérons te revoir bientôt ! 💗"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    await channel.send(embed=embed)

# =====================================================
# 千月 // CHIZUKI
# SYSTEME DE SANCTIONS ET DEMANDES
# =====================================================

# ---------- CONFIGURATION ----------

SANCTION_CHANNEL_ID = 1572625953505550376
SANCTION_REQUEST_CHANNEL_ID = 1582158064793030766

OWNER_ROLE_ID = 1524042781377691748
PRINCE_ROLE_ID = 1529882190509379705
MODERATOR_ROLE_ID = 1530255238366494832

# Le rôle Chizuki est celui du bot.
# Il ne donne aucun droit de modération.

STAFF_ROLE_IDS = {
    OWNER_ROLE_ID,
    PRINCE_ROLE_ID,
    MODERATOR_ROLE_ID
}


# ---------- BASE DE DONNEES ----------

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanction_requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    requester_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    sanction_type TEXT NOT NULL,
    duration INTEGER DEFAULT 0,
    reason TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    message_id INTEGER,
    reviewer_id INTEGER,
    created_at INTEGER NOT NULL,
    processed_at INTEGER
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanctions (
    sanction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    sanction_type TEXT NOT NULL,
    duration INTEGER DEFAULT 0,
    reason TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    active INTEGER DEFAULT 1
)
""")

# Migration douce : mémorise l'administrateur ayant modifié une demande.
try:
    cursor.execute("ALTER TABLE sanction_requests ADD COLUMN edited_by INTEGER")
except sqlite3.OperationalError:
    pass  # La colonne existe déjà.

# Date d'expiration des bans temporaires (migration compatible avec l'ancienne base).
try:
    cursor.execute("ALTER TABLE sanctions ADD COLUMN expires_at INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanction_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    note TEXT NOT NULL,
    created_at INTEGER NOT NULL
)
""")

db.commit()


# ---------- PERMISSIONS ----------

def has_staff_access(member):

    if member.guild_permissions.administrator:
        return True

    return any(
        role.id in STAFF_ROLE_IDS
        for role in member.roles
    )


def is_administrator(member):

    return member.guild_permissions.administrator


# ---------- OUTILS ----------

def sanction_name(sanction_type):

    names = {
        "warn": "Avertissement",
        "timeout": "Mute / Timeout",
        "kick": "Expulsion",
        "ban": "Bannissement"
    }

    return names.get(sanction_type, sanction_type)


def format_duration(minutes):

    if minutes <= 0:
        return "Aucune"

    if minutes < 60:
        return f"{minutes} minute(s)"

    if minutes < 1440:
        return f"{minutes // 60} heure(s)"

    return f"{minutes // 1440} jour(s)"


def format_sanction_duration(sanction_type, minutes):
    if sanction_type == "ban" and minutes == 0:
        return "Définitif"
    return format_duration(minutes)


def parse_ban_duration(value):
    """Convertit 10min, 1j, 1sem ou vide en minutes. Vide = permanent."""
    value = value.strip().lower().replace(" ", "")
    if value == "":
        return 0
    if value.endswith("min"):
        amount = int(value[:-3])
        minutes = amount
    elif value.endswith("sem"):
        amount = int(value[:-3])
        minutes = amount * 7 * 24 * 60
    elif value.endswith("j"):
        amount = int(value[:-1])
        minutes = amount * 24 * 60
    else:
        raise ValueError("Utilise 10min, 1j, 1sem ou laisse vide pour un ban définitif.")
    if minutes <= 0 or minutes > 525600:
        raise ValueError("La durée doit être positive et ne pas dépasser 365 jours.")
    return minutes


async def send_sanction_log(guild, embed):

    channel = guild.get_channel(SANCTION_CHANNEL_ID)

    if channel is None:
        print("[SANCTIONS] Salon de logs introuvable.")
        return

    try:
        await channel.send(embed=embed)

    except discord.HTTPException as error:
        print(f"[SANCTIONS] Erreur de journalisation : {error}")



# =====================================================
# CREATION CENTRALISEE D'UNE DEMANDE
# =====================================================

async def create_sanction_request(
    guild,
    requester,
    member,
    sanction_type,
    duration,
    reason
):
    """Crée une demande en attente sans appliquer la sanction."""

    request_channel = guild.get_channel(SANCTION_REQUEST_CHANNEL_ID)

    if not isinstance(request_channel, discord.TextChannel):
        return None, "Salon des demandes introuvable."

    now = int(datetime.datetime.now().timestamp())

    # Enregistrement dans la base de données.
    cursor.execute("""
        INSERT INTO sanction_requests (
            guild_id,
            requester_id,
            member_id,
            sanction_type,
            duration,
            reason,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        guild.id,
        requester.id,
        member.id,
        sanction_type,
        duration,
        reason.strip(),
        now
    ))

    request_id = cursor.lastrowid
    db.commit()

    # -------------------------------------------------
    # EMBED PRINCIPAL
    # -------------------------------------------------

    embed = discord.Embed(
        title=f"🔨 Demande de sanction · #{request_id}",
        description=(
            "Une demande attend la décision d'un administrateur.\n"
            "Aucune sanction ne sera appliquée avant validation."
        ),
        color=COLOR
    )

    embed.add_field(
        name="Demandeur",
        value=requester.mention,
        inline=True
    )

    embed.add_field(
        name="Membre",
        value=f"{member.mention} (`{member.id}`)",
        inline=True
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    embed.add_field(
        name="Sanction demandée",
        value=sanction_name(sanction_type),
        inline=True
    )

    embed.add_field(
        name="Durée",
        value=format_sanction_duration(sanction_type, duration),
        inline=True
    )

    embed.add_field(
        name="Raison",
        value=reason.strip(),
        inline=False
    )

    embed.add_field(
        name="Demandée le",
        value=f"<t:{now}:F>",
        inline=False
    )

    embed.set_footer(
        text=f"Demande #{request_id} • En attente de validation"
    )

    # -------------------------------------------------
    # EMBED DE LA BANNIÈRE
    # -------------------------------------------------

    banner_embed = discord.Embed(
        color=COLOR
    )

    banner_embed.set_image(
        url=SANCTION_BANNER_URL
    )

    # -------------------------------------------------
    # ENVOI DU MESSAGE UNIQUE
    # -------------------------------------------------

    try:

        message = await request_channel.send(
            content=f"<@&{OWNER_ROLE_ID}> <@&{PRINCE_ROLE_ID}>",
            embeds=[
                banner_embed,
                embed
            ],
            view=SanctionReviewView(),
            allowed_mentions=discord.AllowedMentions(
                roles=True,
                users=False,
                everyone=False
            )
        )

    except discord.HTTPException as error:

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'failed'
            WHERE request_id = ?
        """, (request_id,))

        db.commit()

        print(
            f"[SANCTIONS] Impossible de publier "
            f"la demande #{request_id} : {error}"
        )

        return None, "Impossible d'envoyer la demande dans le salon prévu."

    # -------------------------------------------------
    # SAUVEGARDE DE L'ID DU MESSAGE
    # -------------------------------------------------

    cursor.execute("""
        UPDATE sanction_requests
        SET message_id = ?
        WHERE request_id = ?
    """, (
        message.id,
        request_id
    ))

    db.commit()

    return request_id, None

# =====================================================
# MODIFICATION D'UNE DEMANDE EN ATTENTE
# =====================================================

class SanctionEditModal(discord.ui.Modal):

    def __init__(self, request_id, message_id, channel_id,
                 sanction_type, duration, reason):
        super().__init__(title=f"Modifier la demande #{request_id}")
        self.request_id = request_id
        self.message_id = message_id
        self.channel_id = channel_id

        self.sanction_field = discord.ui.TextInput(
            label="Type : warn, timeout, kick ou ban",
            placeholder="warn / timeout / kick / ban",
            default=sanction_type,
            max_length=20,
            required=True
        )
        self.duration_field = discord.ui.TextInput(
            label="Durée du ban ou du timeout",
            placeholder="Ban : 10min, 1j, 1sem ou vide = définitif",
            default=("" if sanction_type == "ban" and duration == 0 else (f"{duration}min" if sanction_type == "ban" else str(duration))),
            max_length=10,
            required=(sanction_type != "ban")
        )
        self.reason_field = discord.ui.TextInput(
            label="Motif de la sanction",
            default=reason,
            style=discord.TextStyle.paragraph,
            max_length=400,
            required=True
        )

        self.add_item(self.sanction_field)
        self.add_item(self.duration_field)
        self.add_item(self.reason_field)

    async def on_submit(self, interaction: discord.Interaction):

        if interaction.guild is None or not is_administrator(interaction.user):
            return await interaction.response.send_message(
                "❌ Seuls les administrateurs peuvent modifier une demande.",
                ephemeral=True
            )

        aliases = {
            "warn": "warn",
            "avertissement": "warn",
            "timeout": "timeout",
            "mute": "timeout",
            "kick": "kick",
            "expulsion": "kick",
            "ban": "ban",
            "bannissement": "ban"
        }
        raw_type = self.sanction_field.value.strip().lower()
        sanction_type = aliases.get(raw_type)

        if sanction_type is None:
            return await interaction.response.send_message(
                "❌ Type invalide. Utilise warn, timeout, kick ou ban.",
                ephemeral=True
            )

        try:
            if sanction_type == "ban":
                duration = parse_ban_duration(self.duration_field.value)
            elif sanction_type == "timeout":
                duration = int(self.duration_field.value.strip())
            else:
                duration = 0
        except ValueError as error:
            return await interaction.response.send_message(
                f"❌ {error}", ephemeral=True
            )

        reason = self.reason_field.value.strip()
        if not reason:
            return await interaction.response.send_message(
                "❌ Le motif ne peut pas être vide.",
                ephemeral=True
            )

        if sanction_type == "timeout":
            if duration < 1 or duration > 40320:
                return await interaction.response.send_message(
                    "❌ Un timeout doit durer entre 1 et 40 320 minutes.",
                    ephemeral=True
                )
        elif sanction_type != "ban":
            duration = 0

        cursor.execute("""
            UPDATE sanction_requests
            SET sanction_type = ?, duration = ?, reason = ?, edited_by = ?
            WHERE request_id = ? AND guild_id = ? AND status = 'pending'
        """, (
            sanction_type,
            duration,
            reason,
            interaction.user.id,
            self.request_id,
            interaction.guild.id
        ))
        db.commit()

        if cursor.rowcount != 1:
            return await interaction.response.send_message(
                "❌ Cette demande n'est plus en attente ou a déjà été traitée.",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        channel = interaction.guild.get_channel(self.channel_id)
        if channel is None:
            try:
                channel = await interaction.guild.fetch_channel(self.channel_id)
            except discord.HTTPException:
                channel = None

        if channel is None:
            return await interaction.followup.send(
                "La demande a été modifiée dans la base, mais son message est introuvable.",
                ephemeral=True
            )

        try:
            request_message = await channel.fetch_message(self.message_id)
        except discord.HTTPException:
            return await interaction.followup.send(
                "La demande a été modifiée, mais son message Discord est introuvable.",
                ephemeral=True
            )

        cursor.execute("""
            SELECT requester_id, member_id, created_at
            FROM sanction_requests
            WHERE request_id = ?
        """, (self.request_id,))
        row = cursor.fetchone()
        if row is None:
            return await interaction.followup.send(
                "Demande introuvable après modification.",
                ephemeral=True
            )

        requester_id, member_id, created_at = row
        embed = discord.Embed(
            title=f"🔨 Demande de sanction · #{self.request_id}",
            description="Demande modifiée. Elle attend toujours la validation d'un administrateur.",
            color=COLOR
        )
        embed.add_field(name="Demandeur", value=f"<@{requester_id}>", inline=True)
        embed.add_field(name="Membre", value=f"<@{member_id}> (`{member_id}`)", inline=True)
        edited_member = interaction.guild.get_member(member_id)
        if edited_member is not None:
            embed.set_thumbnail(url=edited_member.display_avatar.url)
        embed.add_field(name="Sanction demandée", value=sanction_name(sanction_type), inline=True)
        embed.add_field(name="Durée", value=format_sanction_duration(sanction_type, duration), inline=True)
        embed.add_field(name="Raison", value=reason, inline=False)
        embed.add_field(name="Demandée le", value=f"<t:{created_at}:F>", inline=True)
        embed.add_field(name="Modifiée par", value=interaction.user.mention, inline=True)
        embed.set_footer(text=f"Demande #{self.request_id} • En attente de validation")

       
        # La bannière reste au-dessus de la fiche après modification.
        existing_embeds = request_message.embeds

        if len(existing_embeds) >= 2:
            await request_message.edit(
                embeds=[existing_embeds[0], embed],
                view=SanctionReviewView()
            )
        else:
            await request_message.edit(
                embed=embed,
                view=SanctionReviewView()
            )

        await interaction.followup.send(
            "✅ Demande modifiée. Elle n'a pas encore été appliquée : clique sur Valider pour l'exécuter.",
            ephemeral=True
        )


# =====================================================
# VALIDATION DES DEMANDES
# =====================================================

class SanctionReviewView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    # -------------------------------------------------
    # CONSERVATION DE LA BANNIÈRE
    # -------------------------------------------------

    async def update_request_message(self, interaction, embed, view=None):
        """
        Conserve la première embed (bannière) et remplace
        uniquement la fiche de demande.
        """
        existing_embeds = interaction.message.embeds

        if len(existing_embeds) >= 2:
            banner_embed = existing_embeds[0]

            await interaction.message.edit(
                embeds=[banner_embed, embed],
                view=view
            )
        else:
            await interaction.message.edit(
                embed=embed,
                view=view
            )

    # -------------------------------------------------
    # RÉCUPÉRATION DE LA DEMANDE
    # -------------------------------------------------

    async def get_pending_request(self, interaction):

        if interaction.guild is None:
            await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.",
                ephemeral=True
            )
            return None

        if not is_administrator(interaction.user):
            await interaction.response.send_message(
                "❌ Seuls les administrateurs Discord peuvent valider, refuser ou modifier une demande.",
                ephemeral=True
            )
            return None

        cursor.execute("""
            SELECT request_id, requester_id, member_id,
                   sanction_type, duration, reason, status, created_at
            FROM sanction_requests
            WHERE message_id = ? AND guild_id = ?
        """, (interaction.message.id, interaction.guild.id))

        request = cursor.fetchone()

        if request is None:
            await interaction.response.send_message(
                "❌ Demande introuvable.",
                ephemeral=True
            )
            return None

        if request[6] != "pending":
            await interaction.response.send_message(
                "Cette demande a déjà été traitée.",
                ephemeral=True
            )
            return None

        return request

    # -------------------------------------------------
    # BOUTON : VALIDER
    # -------------------------------------------------

    @discord.ui.button(
        label="Valider",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:sanction_accept"
    )
    async def accept(self, interaction: discord.Interaction, button):
        await self.process_request(interaction, True)

    # -------------------------------------------------
    # BOUTON : REFUSER
    # -------------------------------------------------

    @discord.ui.button(
        label="Refuser",
        emoji="❌",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:sanction_refuse"
    )
    async def refuse(self, interaction: discord.Interaction, button):
        await self.process_request(interaction, False)

    # -------------------------------------------------
    # BOUTON : MODIFIER
    # -------------------------------------------------

    @discord.ui.button(
        label="Modifier",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:sanction_edit"
    )
    async def edit_request(self, interaction: discord.Interaction, button):

        request = await self.get_pending_request(interaction)

        if request is None:
            return

        request_id = request[0]
        sanction_type = request[3]
        duration = request[4]
        reason = request[5]

        await interaction.response.send_modal(
            SanctionEditModal(
                request_id=request_id,
                message_id=interaction.message.id,
                channel_id=interaction.channel_id,
                sanction_type=sanction_type,
                duration=duration,
                reason=reason
            )
        )

    # -------------------------------------------------
    # TRAITEMENT : VALIDATION OU REFUS
    # -------------------------------------------------

    async def process_request(self, interaction, accepted):

        request = await self.get_pending_request(interaction)

        if request is None:
            return

        (
            request_id,
            requester_id,
            member_id,
            sanction_type,
            duration,
            reason,
            status,
            created_at
        ) = request

        now = int(datetime.datetime.now().timestamp())

        # =================================================
        # REFUS DE LA DEMANDE
        # =================================================

        if not accepted:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'refused',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
                AND status = 'pending'
            """, (
                interaction.user.id,
                now,
                request_id
            ))

            db.commit()

            if cursor.rowcount != 1:
                return await interaction.response.send_message(
                    "Cette demande est déjà en cours de traitement.",
                    ephemeral=True
                )

            await interaction.response.defer(ephemeral=True)

            embed = discord.Embed(
                title=f"❌ Demande de sanction · #{request_id}",
                description=(
                    "Cette demande a été refusée.\n"
                    "Aucune sanction n'a été appliquée."
                ),
                color=discord.Color.red()
            )

            embed.add_field(
                name="Demandeur",
                value=f"<@{requester_id}>",
                inline=True
            )

            embed.add_field(
                name="Administrateur",
                value=interaction.user.mention,
                inline=True
            )

            embed.add_field(
                name="Membre concerné",
                value=f"<@{member_id}>",
                inline=False
            )

            embed.add_field(
                name="Sanction demandée",
                value=sanction_name(sanction_type),
                inline=True
            )

            embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            embed.set_footer(
                text=f"Demande #{request_id} • Refusée"
            )

            await send_sanction_log(
                interaction.guild,
                embed
            )

            # Conserve la bannière d'origine.
            await self.update_request_message(
                interaction,
                embed,
                view=None
            )

            return await interaction.followup.send(
                "❌ Demande refusée. Aucune sanction n'a été appliquée.",
                ephemeral=True
            )

        # =================================================
        # VERROUILLAGE DE LA DEMANDE
        # =================================================

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'processing'
            WHERE request_id = ?
            AND status = 'pending'
        """, (request_id,))

        db.commit()

        if cursor.rowcount != 1:
            return await interaction.response.send_message(
                "Cette demande est déjà en cours de traitement.",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        # =================================================
        # APPLICATION DE LA SANCTION
        # =================================================

        try:

            member = interaction.guild.get_member(member_id)

            if member is None:
                member = await interaction.guild.fetch_member(member_id)

            if member.id == interaction.guild.owner_id or member.bot:
                raise ValueError(
                    "Ce membre ne peut pas être sanctionné par ce système."
                )

            if sanction_type == "warn":

                # L'avertissement est enregistré dans l'historique.
                pass

            elif sanction_type == "timeout":

                if duration <= 0:
                    raise ValueError(
                        "Durée du timeout invalide."
                    )

                await member.timeout(
                    datetime.timedelta(minutes=duration),
                    reason=reason
                )

            elif sanction_type == "kick":

                await member.kick(
                    reason=reason
                )

            elif sanction_type == "ban":

                await interaction.guild.ban(
                    member,
                    reason=reason,
                    delete_message_seconds=0
                )

            else:
                raise ValueError(
                    "Type de sanction inconnu."
                )

        except Exception as error:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'failed',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
                AND status = 'processing'
            """, (
                interaction.user.id,
                int(datetime.datetime.now().timestamp()),
                request_id
            ))

            db.commit()

            print(
                f"[SANCTIONS] Échec de validation #{request_id} : {error}"
            )

            failed_embed = discord.Embed(
                title=f"⚠️ Échec de la sanction · Demande #{request_id}",
                description=(
                    "L'administrateur a validé la demande, mais Discord "
                    "n'a pas permis d'appliquer la sanction.\n\n"
                    "Vérifie les permissions du bot et la hiérarchie des rôles."
                ),
                color=discord.Color.orange()
            )

            failed_embed.add_field(
                name="Membre",
                value=f"<@{member_id}>",
                inline=False
            )

            failed_embed.add_field(
                name="Sanction",
                value=sanction_name(sanction_type),
                inline=True
            )

            failed_embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            failed_embed.set_footer(
                text=f"Demande #{request_id} • Échec"
            )

            # Conserve la bannière d'origine.
            await self.update_request_message(
                interaction,
                failed_embed,
                view=None
            )

            return await interaction.followup.send(
                "❌ Impossible d'appliquer la sanction. "
                "La demande est marquée comme échouée.",
                ephemeral=True
            )

        # =================================================
        # ENREGISTREMENT DE LA SANCTION
        # =================================================

        now = int(datetime.datetime.now().timestamp())

        expires_at = (
            now + duration * 60
            if sanction_type == "ban" and duration > 0
            else 0
        )

        cursor.execute("""
            INSERT INTO sanctions (
                request_id,
                guild_id,
                member_id,
                moderator_id,
                sanction_type,
                duration,
                reason,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request_id,
            interaction.guild.id,
            member_id,
            interaction.user.id,
            sanction_type,
            duration,
            reason,
            now,
            expires_at
        ))

        sanction_id = cursor.lastrowid

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'accepted',
                reviewer_id = ?,
                processed_at = ?
            WHERE request_id = ?
            AND status = 'processing'
        """, (
            interaction.user.id,
            now,
            request_id
        ))

        db.commit()

        # =================================================
        # NOTIFICATION PRIVÉE DU MEMBRE
        # =================================================

        try:

            dm_embed = discord.Embed(
                title="千月 // Notification de sanction",
                description=(
                    f"Une sanction a été appliquée sur "
                    f"**{interaction.guild.name}**."
                ),
                color=COLOR
            )

            dm_embed.add_field(
                name="Sanction",
                value=sanction_name(sanction_type),
                inline=True
            )

            dm_embed.add_field(
                name="Durée",
                value=format_sanction_duration(
                    sanction_type,
                    duration
                ),
                inline=True
            )

            dm_embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            dm_embed.set_footer(
                text=f"Dossier de sanction #{sanction_id}"
            )

            await member.send(
                embed=dm_embed
            )

        except discord.HTTPException:
            print(
                "[SANCTIONS] DM impossible pour ce membre."
            )

        # =================================================
        # STATISTIQUES DU MEMBRE
        # =================================================

        cursor.execute("""
            SELECT COUNT(*)
            FROM sanctions
            WHERE member_id = ?
            AND guild_id = ?
        """, (
            member_id,
            interaction.guild.id
        ))

        total_sanctions = cursor.fetchone()[0]

        cursor.execute("""
            SELECT COUNT(*)
            FROM sanctions
            WHERE member_id = ?
            AND guild_id = ?
            AND sanction_type = 'warn'
            AND active = 1
        """, (
            member_id,
            interaction.guild.id
        ))

        active_warns = cursor.fetchone()[0]

        # =================================================
        # FICHE FINALE DE SANCTION
        # =================================================

        log_embed = discord.Embed(
            title=f"🔨 Demande de sanction · `#{request_id}`",
            description=(
                "✅ **Acceptée**\n\n"
                f"👤 **Demandeur :** <@{requester_id}>\n"
                f"🧑 **Membre :** <@{member_id}> (`{member_id}`)\n"
                f"📚 **Dossier :** {total_sanctions} sanction(s) · "
                f"{active_warns} avertissement(s) actif(s)"
            ),
            color=COLOR
        )

        log_embed.set_thumbnail(
            url=member.display_avatar.url
        )

        log_embed.add_field(
            name="🔨 Sanction demandée",
            value=(
                f"{sanction_name(sanction_type)} · "
                f"**{format_sanction_duration(sanction_type, duration)}**"
            ),
            inline=False
        )

        log_embed.add_field(
            name="📝 Raison",
            value=reason,
            inline=False
        )

        log_embed.add_field(
            name="🕒 Demandée le",
            value=f"<t:{created_at}:F>",
            inline=False
        )

        log_embed.add_field(
            name="✅ Acceptée par",
            value=(
                f"{interaction.user.mention} le <t:{now}:F> "
                f"→ sanction `#{sanction_id}`"
            ),
            inline=False
        )

        log_embed.set_footer(
            text="Demande traitée une seule fois · Journalisée"
        )

        await send_sanction_log(
            interaction.guild,
            log_embed
        )

        # Conserve la bannière d'origine.
        await self.update_request_message(
            interaction,
            log_embed,
            view=None
        )

        await interaction.followup.send(
            f"✅ Sanction appliquée. Dossier #{sanction_id}.",
            ephemeral=True
        )


# =====================================================
# COMMANDE : DEMANDE DE SANCTION
# =====================================================

@bot.tree.command(
    name="demande-sanction",
    description="Créer une demande de sanction pour un membre"
)
@app_commands.choices(sanction=[
    app_commands.Choice(
        name="Avertissement",
        value="warn"
    ),
    app_commands.Choice(
        name="Mute / Timeout",
        value="timeout"
    ),
    app_commands.Choice(
        name="Expulsion",
        value="kick"
    ),
    app_commands.Choice(
        name="Bannissement",
        value="ban"
    )
])
async def demande_sanction(
    interaction: discord.Interaction,
    membre: discord.Member,
    sanction: app_commands.Choice[str],
    raison: str,
    duree_minutes: app_commands.Range[int, 0, 40320] = 0
):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    if not has_staff_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès aux demandes de sanctions.",
            ephemeral=True
        )

    if membre.id == interaction.user.id or membre.bot:
        return await interaction.response.send_message(
            "❌ Tu ne peux pas demander cette sanction pour toi-même "
            "ou pour un bot.",
            ephemeral=True
        )

    if not raison.strip() or len(raison) > 400:
        return await interaction.response.send_message(
            "Le motif doit contenir entre 1 et 400 caractères.",
            ephemeral=True
        )

    sanction_type = sanction.value

    if sanction_type == "timeout" and duree_minutes <= 0:
        return await interaction.response.send_message(
            "Un timeout doit avoir une durée supérieure à zéro.",
            ephemeral=True
        )

    if sanction_type != "timeout":
        duree_minutes = 0

    request_id, error = await create_sanction_request(
        interaction.guild,
        interaction.user,
        membre,
        sanction_type,
        duree_minutes,
        raison
    )

    if error:
        return await interaction.response.send_message(
            f"❌ {error}",
            ephemeral=True
        )

    await interaction.response.send_message(
        f"✅ Ta demande **#{request_id}** a été envoyée "
        "dans le salon des demandes. "
        "Aucune sanction ne sera appliquée avant validation administrative.",
        ephemeral=True
    )

# =====================================================
# EXPIRATION AUTOMATIQUE DES BANS TEMPORAIRES
# =====================================================

@tasks.loop(seconds=60)
async def check_temporary_bans():
    now = int(datetime.datetime.now().timestamp())
    cursor.execute("""
        SELECT sanction_id, guild_id, member_id
        FROM sanctions
        WHERE sanction_type = 'ban' AND active = 1
          AND expires_at > 0 AND expires_at <= ?
    """, (now,))
    expired = cursor.fetchall()

    for sanction_id, guild_id, member_id in expired:
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        try:
            await guild.unban(
                discord.Object(id=member_id),
                reason=f"Fin automatique du ban temporaire #{sanction_id}"
            )
        except discord.NotFound:
            pass  # Déjà débanni manuellement.
        except discord.HTTPException as error:
            print(f"[SANCTIONS] Échec du débannissement #{sanction_id}: {error}")
            continue

        cursor.execute(
            "UPDATE sanctions SET active = 0 WHERE sanction_id = ?",
            (sanction_id,)
        )
        db.commit()
        print(f"[SANCTIONS] Ban temporaire #{sanction_id} terminé.")


@check_temporary_bans.before_loop
async def before_check_temporary_bans():
    await bot.wait_until_ready()


# =====================================================
# COMMANDE : ANNULER UNE SANCTION
# =====================================================

@bot.tree.command(
    name="annuler-sanction",
    description="Annuler une sanction active à partir de son numéro"
)
@app_commands.describe(sanction_id="Numéro de sanction visible dans le dossier")
async def annuler_sanction(interaction: discord.Interaction, sanction_id: int):
    if interaction.guild is None or not is_administrator(interaction.user):
        return await interaction.response.send_message(
            "❌ Seuls les administrateurs Discord peuvent annuler une sanction.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT member_id, sanction_type, active
        FROM sanctions
        WHERE sanction_id = ? AND guild_id = ?
    """, (sanction_id, interaction.guild.id))
    row = cursor.fetchone()
    if row is None:
        return await interaction.response.send_message("❌ Sanction introuvable.", ephemeral=True)

    member_id, sanction_type, active = row
    if not active:
        return await interaction.response.send_message("Cette sanction est déjà inactive.", ephemeral=True)
    if sanction_type == "kick":
        return await interaction.response.send_message(
            "❌ Un kick ne peut pas être annulé. Le membre peut rejoindre avec une invitation.",
            ephemeral=True
        )

    try:
        if sanction_type == "ban":
            await interaction.guild.unban(
                discord.Object(id=member_id),
                reason=f"Sanction #{sanction_id} annulée par {interaction.user}"
            )
        elif sanction_type == "timeout":
            member = interaction.guild.get_member(member_id)
            if member is None:
                member = await interaction.guild.fetch_member(member_id)
            await member.timeout(None, reason=f"Sanction #{sanction_id} annulée")
        # Un warn n'a pas d'action Discord à retirer : on le marque inactif.
    except discord.NotFound:
        if sanction_type == "ban":
            return await interaction.response.send_message("Ce membre n'est déjà plus banni.", ephemeral=True)
        return await interaction.response.send_message("Membre introuvable sur le serveur.", ephemeral=True)
    except discord.HTTPException as error:
        return await interaction.response.send_message(
            f"❌ Discord a refusé l'annulation : {error}", ephemeral=True
        )

    cursor.execute("UPDATE sanctions SET active = 0 WHERE sanction_id = ?", (sanction_id,))
    db.commit()
    await interaction.response.send_message(
        f"✅ Sanction **#{sanction_id}** annulée. Type : **{sanction_name(sanction_type)}**.",
        ephemeral=True
    )


# =====================================================
# COMMANDE : HISTORIQUE DES SANCTIONS
# =====================================================

@bot.tree.command(
    name="sanctions",
    description="Consulter le dossier de sanctions d'un membre"
)
async def sanctions(
    interaction: discord.Interaction,
    membre: discord.Member
):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    if not has_staff_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès aux dossiers de sanctions.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT sanction_id, sanction_type, duration,
               reason, moderator_id, created_at
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
        ORDER BY sanction_id DESC
        LIMIT 10
    """, (
        interaction.guild.id,
        membre.id
    ))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="千月 // DOSSIER DE SANCTIONS",
        description=(
            f"Membre : {membre.mention}\n"
            f"Identifiant : `{membre.id}`"
        ),
        color=COLOR
    )

    if not results:

        embed.add_field(
            name="Historique",
            value="Aucune sanction enregistrée.",
            inline=False
        )

    else:

        for (
            sanction_id,
            sanction_type,
            duration,
            reason,
            moderator_id,
            created_at
        ) in results:

            embed.add_field(
                name=f"Sanction #{sanction_id} · {sanction_name(sanction_type)}",
                value=(
                    f"**Motif :** {reason}\n"
                    f"**Durée :** {format_sanction_duration(sanction_type, duration)}\n"
                    f"**Responsable :** <@{moderator_id}>\n"
                    f"**Date :** <t:{created_at}:F>"
                ),
                inline=False
            )

    embed.set_footer(
        text="千月 // CHIZUKI • Dossiers de modération"
    )

    await interaction.response.send_message(
        embed=embed,
        ephemeral=True
    )

# =====================================================
# 千月 // CHIZUKI
# PANNEAU INTERACTIF DES SANCTIONS
# =====================================================

# Seuls Owner, Prince et les administrateurs Discord
# peuvent ouvrir le panneau complet.

def has_sanction_panel_access(member):
    if member.guild_permissions.administrator:
        return True

    return any(
        role.id in STAFF_ROLE_IDS
        for role in member.roles
    )


# ---------- AFFICHAGE DU DOSSIER ----------

async def show_sanction_file(interaction, member):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette action doit être effectuée sur le serveur.",
            ephemeral=True
        )

    if not has_sanction_panel_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès à ce dossier.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT sanction_id, sanction_type, duration,
               reason, moderator_id, created_at
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
        ORDER BY sanction_id DESC
        LIMIT 10
    """, (interaction.guild.id, member.id))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="⚖️ DOSSIER DE SANCTIONS",
        description=(
            f"**Membre :** {member.mention}\n"
            f"**Identifiant :** `{member.id}`"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    if not results:
        embed.add_field(
            name="Historique",
            value="Aucune sanction enregistrée.",
            inline=False
        )
    else:
        for sanction_id, sanction_type, duration, reason, moderator_id, created_at in results:
            embed.add_field(
                name=f"Sanction #{sanction_id} • {sanction_name(sanction_type)}",
                value=(
                    f"**Motif :** {reason}\n"
                    f"**Durée :** {format_sanction_duration(sanction_type, duration)}\n"
                    f"**Responsable :** <@{moderator_id}>\n"
                    f"**Date :** <t:{created_at}:F>"
                ),
                inline=False
            )

    embed.set_footer(
        text="千月 // CHIZUKI • Dossier confidentiel"
    )

    await interaction.response.send_message(
        embed=embed,
        view=SanctionFileView(member.id),
        ephemeral=True
    )


# ---------- ACTIONS DEPUIS LE DOSSIER ----------

class SanctionActionModal(discord.ui.Modal):

    def __init__(self, member_id, sanction_type):
        super().__init__(title=f"Demande : {sanction_name(sanction_type)}")
        self.member_id = member_id
        self.sanction_type = sanction_type

        self.reason_field = discord.ui.TextInput(
            label="Motif de la sanction",
            placeholder="Explique la raison de la demande...",
            style=discord.TextStyle.paragraph,
            max_length=400,
            required=True
        )
        self.duration_field = discord.ui.TextInput(
            label="Durée du ban ou du timeout",
            placeholder="Ban : 10min, 1j, 1sem ou vide = définitif",
            default="" if sanction_type == "ban" else "0",
            max_length=10,
            required=(sanction_type != "ban")
        )
        self.add_item(self.reason_field)
        self.add_item(self.duration_field)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.", ephemeral=True
            )
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.", ephemeral=True
            )

        reason = self.reason_field.value.strip()
        if not reason:
            return await interaction.response.send_message(
                "❌ Le motif ne peut pas être vide.", ephemeral=True
            )
        try:
            if self.sanction_type == "ban":
                duration = parse_ban_duration(self.duration_field.value)
            elif self.sanction_type == "timeout":
                duration = int(self.duration_field.value.strip())
            else:
                duration = 0
        except ValueError as error:
            return await interaction.response.send_message(
                f"❌ {error}", ephemeral=True
            )

        if self.sanction_type == "timeout":
            if duration < 1 or duration > 40320:
                return await interaction.response.send_message(
                    "❌ Le timeout doit durer entre 1 et 40 320 minutes.", ephemeral=True
                )

        member = interaction.guild.get_member(self.member_id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(self.member_id)
            except discord.HTTPException:
                return await interaction.response.send_message(
                    "❌ Membre introuvable.", ephemeral=True
                )

        if member.id in (interaction.user.id, interaction.guild.owner_id) or member.bot:
            return await interaction.response.send_message(
                "❌ Cette demande ne peut pas être créée pour ce membre.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        request_id, error = await create_sanction_request(
            interaction.guild, interaction.user, member,
            self.sanction_type, duration, reason
        )
        if error:
            return await interaction.followup.send(f"❌ {error}", ephemeral=True)

        await interaction.followup.send(
            f"✅ Demande **#{request_id}** envoyée dans le salon des demandes. "
            "Aucune sanction ne sera appliquée avant validation par un administrateur.",
            ephemeral=True
        )


class SanctionNoteModal(discord.ui.Modal, title="Ajouter une note au dossier"):

    note_text = discord.ui.TextInput(
        label="Note interne",
        placeholder="Note visible uniquement par le staff autorisé...",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=True
    )

    def __init__(self, member_id):
        super().__init__(title="Ajouter une note au dossier")
        self.member_id = member_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à cette action.", ephemeral=True
            )
        note = self.note_text.value.strip()
        if not note:
            return await interaction.response.send_message(
                "La note ne peut pas être vide.", ephemeral=True
            )
        cursor.execute("""
            INSERT INTO sanction_notes (guild_id, member_id, author_id, note, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            interaction.guild.id, self.member_id, interaction.user.id, note,
            int(datetime.datetime.now().timestamp())
        ))
        db.commit()
        await interaction.response.send_message(
            "📝 Note ajoutée au dossier du membre.", ephemeral=True
        )


class SanctionMoreActions(discord.ui.Select):

    def __init__(self, member_id):
        self.member_id = member_id
        super().__init__(
            placeholder="Plus d'actions...",
            min_values=1, max_values=1,
            options=[
                discord.SelectOption(label="Kick", value="kick", emoji="👢"),
                discord.SelectOption(label="Consulter les notes", value="notes", emoji="📝")
            ]
        )

    async def callback(self, interaction: discord.Interaction):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.", ephemeral=True
            )
        action = self.values[0]
        if action == "kick":
            return await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "kick")
            )

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.", ephemeral=True
            )
        cursor.execute("""
            SELECT note, author_id, created_at
            FROM sanction_notes
            WHERE guild_id = ? AND member_id = ?
            ORDER BY note_id DESC LIMIT 10
        """, (interaction.guild.id, self.member_id))
        notes = cursor.fetchall()
        embed = discord.Embed(
            title="📝 Notes internes",
            description=f"Dossier du membre `{self.member_id}`",
            color=COLOR
        )
        if not notes:
            embed.add_field(name="Notes", value="Aucune note enregistrée.", inline=False)
        else:
            for note, author_id, created_at in notes:
                embed.add_field(
                    name=f"Par <@{author_id}> • <t:{created_at}:R>",
                    value=note, inline=False
                )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class SanctionFileView(discord.ui.View):

    def __init__(self, member_id):
        super().__init__(timeout=300)
        self.member_id = member_id
        self.add_item(SanctionMoreActions(member_id))

    @discord.ui.button(label="Warn", emoji="⚠️", style=discord.ButtonStyle.secondary)
    async def warn(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "warn"))

    @discord.ui.button(label="Mute", emoji="🔇", style=discord.ButtonStyle.primary)
    async def mute(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "timeout"))

    @discord.ui.button(label="Ban", emoji="🔨", style=discord.ButtonStyle.danger)
    async def ban(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "ban"))

    @discord.ui.button(label="Note", emoji="📝", style=discord.ButtonStyle.secondary)
    async def note(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionNoteModal(self.member_id))


# ---------- RECHERCHE PAR IDENTIFIANT ----------

class SanctionSearchModal(discord.ui.Modal):

    def __init__(self):
        super().__init__(title="Rechercher un membre")

    member_id = discord.ui.TextInput(
        label="Identifiant Discord du membre",
        placeholder="Exemple : 123456789012345678",
        max_length=20
    )

    async def on_submit(self, interaction):

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette recherche doit être effectuée sur le serveur.",
                ephemeral=True
            )

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        try:
            target_id = int(self.member_id.value.strip())

            member = interaction.guild.get_member(target_id)

            if member is None:
                member = await interaction.guild.fetch_member(target_id)

        except ValueError:
            return await interaction.response.send_message(
                "❌ Identifiant invalide.",
                ephemeral=True
            )

        except discord.NotFound:
            return await interaction.response.send_message(
                "❌ Aucun membre trouvé avec cet identifiant.",
                ephemeral=True
            )

        except discord.HTTPException:
            return await interaction.response.send_message(
                "❌ Impossible de rechercher ce membre.",
                ephemeral=True
            )

        await show_sanction_file(interaction, member)


# ---------- LISTE DES MEMBRES ----------

class SanctionMemberSelect(discord.ui.UserSelect):

    def __init__(self):
        super().__init__(
            placeholder="Sélectionner un membre...",
            min_values=1,
            max_values=1,
            custom_id="chizuki:sanction_member_select"
        )

    async def callback(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        member = self.values[0]

        if not isinstance(member, discord.Member):
            try:
                member = await interaction.guild.fetch_member(member.id)
            except discord.HTTPException:
                return await interaction.response.send_message(
                    "❌ Impossible de trouver ce membre.",
                    ephemeral=True
                )

        await show_sanction_file(interaction, member)
        
# ==================================================
# PANNEAU PRINCIPAL DES SANCTIONS
# ==================================================

class SanctionPanelView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(SanctionMemberSelect())

    @discord.ui.button(
        label="Rechercher membre avec ID",
        emoji="🔍",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:search_member"
    )
    async def search_member(self, interaction, button):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        await interaction.response.send_modal(
            SanctionSearchModal()
        )

# ==================================================
# BANNIÈRE
# ==================================================

SANCTION_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/sanction.png"


# ==================================================
# COMMANDE /PANEL-SANCTIONS
# ==================================================

@bot.tree.command(
    name="panel-sanctions",
    description="Installer le panneau permanent des sanctions"
)
async def panel_sanctions(interaction: discord.Interaction):

    if not has_sanction_panel_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès au panneau de sanctions.",
            ephemeral=True
        )

    embed = discord.Embed(
        title="🔨・GESTION DES SANCTIONS",
        description=(
            "Bienvenue dans le centre de gestion des sanctions de Chizuki.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🔎 **Rechercher un membre**\n"
            "Recherche un membre grâce à son identifiant Discord.\n\n"
            "👤 **Sélectionner un membre**\n"
            "Choisis directement un membre dans la liste.\n\n"
            "📁 **Dossier confidentiel**\n"
            "Consulte son historique et prépare une demande de sanction.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🔒 Les dossiers sont réservés au staff autorisé."
        ),
        color=COLOR
    )

    embed.set_footer(
        text="千月 // CHIZUKI • Gestion des sanctions"
    )

    embed.set_image(url=SANCTION_BANNER_URL)

    if interaction.guild is None or interaction.channel is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée dans un salon du serveur.",
            ephemeral=True
        )

    await interaction.response.defer(ephemeral=True)

    # Réutilise le panneau déjà installé dans ce salon lorsqu'il existe.
    cursor.execute("""
        SELECT channel_id, message_id
        FROM permanent_panels
        WHERE panel_name = ?
    """, ("sanctions",))
    panel_data = cursor.fetchone()

    message = None
    if panel_data and panel_data[0] == interaction.channel.id:
        try:
            message = await interaction.channel.fetch_message(panel_data[1])
            await message.edit(embed=embed, view=SanctionPanelView())
        except discord.NotFound:
            message = None

    if message is None:
        message = await interaction.channel.send(
            embed=embed,
            view=SanctionPanelView()
        )

    cursor.execute("""
        INSERT OR REPLACE INTO permanent_panels
        (panel_name, channel_id, message_id)
        VALUES (?, ?, ?)
    """, ("sanctions", interaction.channel.id, message.id))
    db.commit()

    await interaction.followup.send(
        "✅ Le panneau des sanctions est installé ou actualisé.",
        ephemeral=True
    )
    


# =====================================================
# 千月 // CHIZUKI
# SYSTEME DE TICKETS PERSISTANTS
# =====================================================

# Mets le fichier image généré dans la racine du dépôt GitHub sous le nom
# support.png. Le lien ci-dessous affichera la bannière dans l'embed Discord.
SUPPORT_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/support.png"

# Facultatif : ID de la catégorie Discord où créer les tickets.
# Laisse None pour utiliser la catégorie du salon où /panel-tickets est lancé.
TICKET_CATEGORY_ID = None

# Facultatif : lien d'invitation vers le serveur de support.
SUPPORT_SERVER_URL = "https://discord.com"

TICKET_LIMIT_PER_MEMBER = 2

cursor.execute("""
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL UNIQUE,
    user_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    claimed_by INTEGER,
    created_at INTEGER NOT NULL,
    closed_at INTEGER
)
""")
db.commit()

TICKET_TYPES = {
    "support": ("⚙️", "Aide / Support", "Une question ou un problème sur le serveur."),
    "partenariat": ("❤️", "Partenariat", "Proposer un partenariat."),
    "signalement": ("🚨", "Signalement", "Signaler un membre ou un comportement.")
}


def ticket_staff_access(member: discord.Member) -> bool:
    return has_staff_access(member)


def ticket_embed(title: str, description: str) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=COLOR)


async def create_ticket(interaction: discord.Interaction, ticket_type: str):
    if interaction.guild is None:
        return await interaction.response.send_message(
            "Les tickets peuvent uniquement être créés depuis le serveur.",
            ephemeral=True
        )

    if ticket_type not in TICKET_TYPES:
        return await interaction.response.send_message(
            "Cette catégorie de ticket est invalide.", ephemeral=True
        )

    cursor.execute(
        "SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND user_id = ? AND status = 'open'",
        (interaction.guild.id, interaction.user.id)
    )
    open_count = cursor.fetchone()[0]

    if open_count >= TICKET_LIMIT_PER_MEMBER:
        return await interaction.response.send_message(
            f"❌ Tu as déjà {TICKET_LIMIT_PER_MEMBER} tickets ouverts. Ferme-en un avant d'en créer un autre.",
            ephemeral=True
        )

    category = None
    if TICKET_CATEGORY_ID:
        category = interaction.guild.get_channel(TICKET_CATEGORY_ID)
        if category is None:
            try:
                category = await interaction.guild.fetch_channel(TICKET_CATEGORY_ID)
            except discord.HTTPException:
                category = None
    else:
        category = interaction.channel.category if isinstance(interaction.channel, discord.TextChannel) else None

    if category is not None and not isinstance(category, discord.CategoryChannel):
        category = None

    overwrites = {
        interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
        interaction.user: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            attach_files=True, embed_links=True
        ),
        interaction.guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            manage_channels=True, manage_messages=True
        )
    }

    for role_id in STAFF_ROLE_IDS:
        role = interaction.guild.get_role(role_id)
        if role:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_messages=True, attach_files=True, embed_links=True
            )

    emoji, label, description = TICKET_TYPES[ticket_type]
    safe_name = ''.join(ch.lower() if ch.isalnum() else '-' for ch in interaction.user.display_name)
    safe_name = '-'.join(part for part in safe_name.split('-') if part)[:35] or 'membre'

    await interaction.response.defer(ephemeral=True)

    try:
        channel = await interaction.guild.create_text_channel(
            name=f"{ticket_type}-{safe_name}",
            category=category,
            overwrites=overwrites,
            topic=f"Ticket {ticket_type} de {interaction.user} ({interaction.user.id})"
        )

        created_at = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        cursor.execute("""
            INSERT INTO tickets (guild_id, channel_id, user_id, category, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
        """, (interaction.guild.id, channel.id, interaction.user.id, ticket_type, created_at))
        ticket_id = cursor.lastrowid
        db.commit()

        embed = ticket_embed(
            f"{emoji} {label} · Ticket #{ticket_id}",
            f"Bienvenue {interaction.user.mention}.\n\n{description}\n\n"
            "Décris ta demande avec le plus de détails possible. Un membre du staff viendra te répondre."
        )
        embed.add_field(name="Membre", value=interaction.user.mention, inline=True)
        embed.add_field(name="Catégorie", value=label, inline=True)
        embed.set_footer(text="千月 // CHIZUKI • Support")

        await channel.send(
            content=f"{interaction.user.mention} " + ' '.join(f"<@&{rid}>" for rid in STAFF_ROLE_IDS if interaction.guild.get_role(rid)),
            embed=embed,
            view=TicketControlView()
        )

        await interaction.followup.send(
            f"✅ Ton ticket a été créé : {channel.mention}", ephemeral=True
        )

    except discord.Forbidden:
        await interaction.followup.send(
            "❌ Chizuki n'a pas les permissions nécessaires pour créer un ticket. Vérifie Gérer les salons et Gérer les rôles/permissions.",
            ephemeral=True
        )
    except discord.HTTPException as error:
        await interaction.followup.send(
            f"❌ Impossible de créer le ticket : `{error}`", ephemeral=True
        )


class TicketPanelView(discord.ui.View):
    """Vue persistante : custom_id fixes et timeout=None."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Serveur de support", emoji="🛡️",
            style=discord.ButtonStyle.link, url=SUPPORT_SERVER_URL, row=1
        ))

    @discord.ui.button(label="Aide / Support", emoji="⚙️", style=discord.ButtonStyle.primary, custom_id="chizuki:tickets:create:support", row=0)
    async def support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await create_ticket(interaction, "support")

    @discord.ui.button(label="Partenariat", emoji="❤️", style=discord.ButtonStyle.primary, custom_id="chizuki:tickets:create:partenariat", row=0)
    async def partenariat(self, interaction: discord.Interaction, button: discord.ui.Button):
        await create_ticket(interaction, "partenariat")

    @discord.ui.button(label="Signalement", emoji="🚨", style=discord.ButtonStyle.primary, custom_id="chizuki:tickets:create:signalement", row=0)
    async def signalement(self, interaction: discord.Interaction, button: discord.ui.Button):
        await create_ticket(interaction, "signalement")

    @discord.ui.button(label="Mes tickets", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="chizuki:tickets:mine", row=1)
    async def mine(self, interaction: discord.Interaction, button: discord.ui.Button):
        cursor.execute("""
            SELECT ticket_id, channel_id, category, status
            FROM tickets WHERE guild_id = ? AND user_id = ?
            ORDER BY ticket_id DESC LIMIT 15
        """, (interaction.guild_id, interaction.user.id))
        rows = cursor.fetchall()
        if not rows:
            return await interaction.response.send_message("Tu n'as encore aucun ticket.", ephemeral=True)
        lines = []
        for ticket_id, channel_id, category, status in rows:
            channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
            channel_text = channel.mention if channel else f"salon indisponible (`{channel_id}`)"
            label = TICKET_TYPES.get(category, ("🎫", category, ""))[1]
            status_text = "Ouvert" if status == "open" else "Fermé"
            lines.append(f"**#{ticket_id}** · {label} · {status_text} · {channel_text}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @discord.ui.button(label="Statistiques", emoji="📊", style=discord.ButtonStyle.secondary, custom_id="chizuki:tickets:stats", row=1)
    async def stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        cursor.execute("SELECT COUNT(*) FROM tickets WHERE guild_id = ?", (interaction.guild_id,))
        total = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND status = 'open'", (interaction.guild_id,))
        opened = cursor.fetchone()[0]
        cursor.execute("SELECT category, COUNT(*) FROM tickets WHERE guild_id = ? GROUP BY category", (interaction.guild_id,))
        counts = dict(cursor.fetchall())
        embed = ticket_embed("📊 Statistiques des tickets", f"**Total :** {total}\n**Ouverts :** {opened}\n**Fermés :** {total-opened}\n\n" + "\n".join(f"{TICKET_TYPES[k][0]} **{TICKET_TYPES[k][1]} :** {counts.get(k, 0)}" for k in TICKET_TYPES))
        await interaction.response.send_message(embed=embed, ephemeral=True)



class TicketControlView(discord.ui.View):
    """Contrôles persistants présents dans chaque ticket."""
    def __init__(self):
        super().__init__(timeout=None)

    def get_ticket(self, channel_id):
        cursor.execute("SELECT ticket_id, guild_id, user_id, category, status, claimed_by FROM tickets WHERE channel_id = ?", (channel_id,))
        return cursor.fetchone()

    @discord.ui.button(label="Prendre en charge", emoji="🙋", style=discord.ButtonStyle.success, custom_id="chizuki:tickets:claim", row=0)
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        row = self.get_ticket(interaction.channel_id)
        if not row or row[4] != 'open':
            return await interaction.response.send_message("Ce ticket n'est pas ouvert.", ephemeral=True)
        if row[5] and row[5] != interaction.user.id:
            return await interaction.response.send_message(f"Ce ticket est déjà pris en charge par <@{row[5]}>.", ephemeral=True)
        cursor.execute("UPDATE tickets SET claimed_by = ? WHERE channel_id = ?", (interaction.user.id, interaction.channel_id))
        db.commit()
        await interaction.response.send_message(f"🙋 Ticket pris en charge par {interaction.user.mention}.")

    @discord.ui.button(label="MP le membre", emoji="✉️", style=discord.ButtonStyle.primary, custom_id="chizuki:tickets:dm", row=0)
    async def dm_member(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        row = self.get_ticket(interaction.channel_id)
        if not row:
            return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
        member = interaction.guild.get_member(row[2]) if interaction.guild else None
        if member is None and interaction.guild:
            try:
                member = await interaction.guild.fetch_member(row[2])
            except discord.HTTPException:
                member = None
        if member is None:
            return await interaction.response.send_message("Membre introuvable.", ephemeral=True)
        await interaction.response.send_modal(TicketDMModal(member.id))

    @discord.ui.button(label="Fermer", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="chizuki:tickets:close", row=0)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = self.get_ticket(interaction.channel_id)
        if not row or row[4] != 'open':
            return await interaction.response.send_message("Ce ticket est déjà fermé ou introuvable.", ephemeral=True)
        if interaction.user.id != row[2] and not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Seul l'auteur ou le staff peut fermer ce ticket.", ephemeral=True)
        cursor.execute("UPDATE tickets SET status = 'closed', closed_at = ? WHERE channel_id = ?", (int(datetime.datetime.now(datetime.timezone.utc).timestamp()), interaction.channel_id))
        db.commit()
        member = interaction.guild.get_member(row[2]) if interaction.guild else None
        if member:
            await interaction.channel.set_permissions(member, view_channel=False)
        await interaction.channel.send(f"🔒 Ticket fermé par {interaction.user.mention}. Le staff peut le rouvrir ou le supprimer.")
        await interaction.response.send_message("Ticket fermé.", ephemeral=True)

    @discord.ui.button(label="Rouvrir", emoji="🔓", style=discord.ButtonStyle.success, custom_id="chizuki:tickets:reopen", row=1)
    async def reopen(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        row = self.get_ticket(interaction.channel_id)
        if not row:
            return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
        if row[4] == 'open':
            return await interaction.response.send_message("Ce ticket est déjà ouvert.", ephemeral=True)
        member = interaction.guild.get_member(row[2]) if interaction.guild else None
        if member:
            await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
        cursor.execute("UPDATE tickets SET status = 'open', closed_at = NULL WHERE channel_id = ?", (interaction.channel_id,))
        db.commit()
        await interaction.response.send_message(f"🔓 Ticket rouvert par {interaction.user.mention}.")

    @discord.ui.button(label="Supprimer", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="chizuki:tickets:delete", row=1)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        row = self.get_ticket(interaction.channel_id)
        if not row:
            return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
        await interaction.response.send_message("🗑️ Suppression du ticket dans quelques secondes.", ephemeral=True)
        cursor.execute("UPDATE tickets SET status = 'deleted', closed_at = ? WHERE channel_id = ?", (int(datetime.datetime.now(datetime.timezone.utc).timestamp()), interaction.channel_id))
        db.commit()
        await asyncio.sleep(3)
        await interaction.channel.delete(reason=f"Ticket supprimé par {interaction.user}")


class TicketDMModal(discord.ui.Modal, title="Envoyer un MP au membre"):
    message = discord.ui.TextInput(label="Message", style=discord.TextStyle.paragraph, max_length=1800, placeholder="Écris le message à envoyer...")

    def __init__(self, member_id: int):
        super().__init__()
        self.member_id = member_id

    async def on_submit(self, interaction: discord.Interaction):
        if not ticket_staff_access(interaction.user):
            return await interaction.response.send_message("❌ Réservé au staff.", ephemeral=True)
        member = interaction.guild.get_member(self.member_id) if interaction.guild else None
        if member is None and interaction.guild:
            try:
                member = await interaction.guild.fetch_member(self.member_id)
            except discord.HTTPException:
                member = None
        if member is None:
            return await interaction.response.send_message("Membre introuvable.", ephemeral=True)
        try:
            await member.send(embed=ticket_embed("💌 Message du support Chizuki", self.message.value))
            await interaction.response.send_message("✅ Message privé envoyé.", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ Le membre n'accepte pas les messages privés.", ephemeral=True)


@bot.tree.command(name="panel-tickets", description="Installer le panneau permanent des tickets")
async def panel_tickets(interaction: discord.Interaction):
    if interaction.guild is None or interaction.channel is None:
        return await interaction.response.send_message("Cette commande doit être utilisée sur le serveur.", ephemeral=True)
    if not ticket_staff_access(interaction.user):
        return await interaction.response.send_message("❌ Tu n'as pas accès à l'installation du panneau.", ephemeral=True)

    embed = discord.Embed(
        title="🛡️ Signalement & aide",
        description=(
            "Un salon privé s'ouvre avec l'équipe concernée.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "⚙️ **Aide / Support**\nUne question, un problème sur le serveur.\n\n"
            "❤️ **Partenariat**\nProposer un partenariat.\n\n"
            "🚨 **Signalement**\nSignaler un membre ou un comportement.\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        color=COLOR
    )
    embed.set_image(url=SUPPORT_BANNER_URL)
    embed.set_footer(text=f"{TICKET_LIMIT_PER_MEMBER} ticket(s) max par membre • Tout abus est sanctionné")

    await interaction.response.defer(ephemeral=True)
    cursor.execute("SELECT channel_id, message_id FROM permanent_panels WHERE panel_name = ?", ("tickets",))
    saved = cursor.fetchone()
    message = None
    if saved and saved[0] == interaction.channel.id:
        try:
            message = await interaction.channel.fetch_message(saved[1])
            await message.edit(embed=embed, view=TicketPanelView())
        except discord.NotFound:
            message = None

    if message is None:
        message = await interaction.channel.send(embed=embed, view=TicketPanelView())

    cursor.execute("""
        INSERT OR REPLACE INTO permanent_panels (panel_name, channel_id, message_id)
        VALUES (?, ?, ?)
    """, ("tickets", interaction.channel.id, message.id))
    db.commit()
    await interaction.followup.send("✅ Le panneau permanent des tickets est installé ou actualisé.", ephemeral=True)

setup_ticket_system(
    bot,
    db,
    cursor,
    STAFF_ROLE_IDS,
    COLOR
)

bot.run(TOKEN)
