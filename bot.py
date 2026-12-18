import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import os
import random
import asyncio
import datetime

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

cursor.execute("""
CREATE TABLE IF NOT EXISTS permanent_panels (
    panel_name TEXT PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL
)
""")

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

db.commit()

temp_channels = {}
mute_tasks = {}
persistent_view_registered = False

# Configuration XP
LEVEL_CHANNEL_ID = None
LEVEL_ROLES = {}

# Configuration AFK
AFK_CHANNEL_ID = 1540043687332028486
AFK_MUTE_DELAY = 600

# Identifiants des rôles
OWNER_ROLE_ID = 1524042781377691748
BOYFRIEND_ROLE_ID = 1529882190509379705
MODERATOR_ROLE_ID = 1530255238366494832

STAFF_ROLE_IDS = {
    OWNER_ROLE_ID,
    BOYFRIEND_ROLE_ID,
    MODERATOR_ROLE_ID
}

# Salons des sanctions
SANCTION_CHANNEL_ID = 1572625953505550376
SANCTION_REQUEST_CHANNEL_ID = 1582158064793030766

SANCTION_BANNER_URL = (
    "https://raw.githubusercontent.com/"
    "zxhanak0/Chizuki/main/sanction.png"
)


def has_staff_access(member):
    if not isinstance(member, discord.Member):
        return False

    if member.guild_permissions.administrator:
        return True

    return any(role.id in STAFF_ROLE_IDS for role in member.roles)


def has_sanction_panel_access(member):
    if not isinstance(member, discord.Member):
        return False

    if member.guild_permissions.administrator:
        return True

    return any(
        role.id in {
            OWNER_ROLE_ID,
            BOYFRIEND_ROLE_ID,
            MODERATOR_ROLE_ID
        }
        for role in member.roles
    )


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
# OUTILS DES SANCTIONS
# ==========================================

def sanction_name(sanction_type):
    names = {
        "warn": "Avertissement",
        "timeout": "Mute / Timeout",
        "kick": "Expulsion",
        "ban": "Bannissement"
    }

    return names.get(sanction_type, "Inconnue")


def format_duration(minutes):
    if not minutes:
        return "Aucune durée"

    if minutes < 60:
        return f"{minutes} minute(s)"

    hours, remaining = divmod(minutes, 60)

    if remaining == 0:
        return f"{hours} heure(s)"

    return f"{hours} heure(s) et {remaining} minute(s)"


async def send_sanction_log(guild, embed):
    channel = guild.get_channel(SANCTION_CHANNEL_ID)

    if channel is None:
        print("[SANCTIONS] Salon des logs introuvable.")
        return

    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        print("[SANCTIONS] Permission manquante pour les logs.")
    except discord.HTTPException as error:
        print(f"[SANCTIONS] Erreur d'envoi du log : {error}")


# ==========================================
# DEMARRAGE
# ==========================================

@bot.event
async def on_ready():
    global persistent_view_registered

    print("--------------------------------")
    print(f"千月 // Chizuki connectée : {bot.user}")
    print("--------------------------------")

    cursor.execute(
        "SELECT channel_id, owner_id FROM temp_voice_channels"
    )

    temp_channels.clear()
    temp_channels.update(dict(cursor.fetchall()))

    if not persistent_view_registered:
        bot.add_view(VoicePanel())
        bot.add_view(SanctionPanelView())
        bot.add_view(SanctionReviewView())

        persistent_view_registered = True

    cursor.execute("""
        SELECT channel_id, message_id
        FROM permanent_panels
        WHERE panel_name = ?
    """, ("sanctions",))

    panel_data = cursor.fetchone()

    if panel_data:
        channel_id, message_id = panel_data
        channel = bot.get_channel(channel_id)

        if channel:
            try:
                await channel.fetch_message(message_id)
                print("Panneau des sanctions récupéré.")
            except discord.NotFound:
                print("Ancien panneau introuvable.")
            except discord.HTTPException as error:
                print(f"Erreur récupération panneau : {error}")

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

    if message.author.bot or message.guild is None:
        return

    user_id = message.author.id

    xp, level, messages = get_profile(user_id)

    xp += random.randint(5, 15)
    messages += 1

    level_channel = (
        message.guild.get_channel(LEVEL_CHANNEL_ID)
        if LEVEL_CHANNEL_ID
        else None
    )

    while xp >= level * 100:

        xp -= level * 100
        level += 1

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

                except discord.Forbidden:
                    print("[XP] Impossible d'attribuer le rôle.")

                except discord.HTTPException as error:
                    print(f"[XP] Erreur de rôle : {error}")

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

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?, messages = ?
        WHERE user_id = ?
    """, (xp, level, messages, user_id))

    db.commit()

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

        overwrite = channel.overwrites_for(interaction.guild.default_role)
        overwrite.connect = False

        await channel.set_permissions(
            interaction.guild.default_role,
            overwrite=overwrite
        )

        await interaction.response.send_message(
            "🔒 Vocal verrouillé.",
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

        overwrite = channel.overwrites_for(interaction.guild.default_role)
        overwrite.connect = None

        await channel.set_permissions(
            interaction.guild.default_role,
            overwrite=overwrite
        )

        await interaction.response.send_message(
            "🔓 Vocal déverrouillé.",
            ephemeral=True
        )


# ==========================================
# CREATION DES VOCAUX TEMPORAIRES
# ==========================================

@bot.event
async def on_voice_state_update(member, before, after):

    if member.bot:
        return

    # ==========================================
    # GESTION DU MINUTEUR AFK
    # ==========================================

    if before.channel != after.channel:

        old_task = mute_tasks.pop(member.id, None)

        if old_task:
            old_task.cancel()

        if (
            after.channel
            and AFK_CHANNEL_ID is not None
            and after.channel.id == AFK_CHANNEL_ID
        ):
            mute_tasks[member.id] = asyncio.create_task(
                afk_mute_timer(member, after.channel)
            )

    # ==========================================
    # CRÉATION D'UN VOCAL TEMPORAIRE
    # ==========================================

    if after.channel and after.channel.id == TEMP_VOICE_CHANNEL_ID:

        category = member.guild.get_channel(TEMP_CATEGORY_ID)

        if category is None:
            print("[VOCAL] Catégorie introuvable.")
            return

        try:
            channel = await member.guild.create_voice_channel(
                name=f"🔊・Vocal de {member.display_name}",
                category=category,
                overwrites={
                    member.guild.default_role: discord.PermissionOverwrite(
                        view_channel=True,
                        connect=True
                    ),
                    member: discord.PermissionOverwrite(
                        view_channel=True,
                        connect=True,
                        manage_channels=True,
                        move_members=True
                    )
                }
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
                title="🔊 Gestion de ton vocal",
                description=(
                    "Bienvenue dans ton salon personnel !\n\n"
                    "Tu peux utiliser les boutons ci-dessous "
                    "pour gérer ton vocal."
                ),
                color=COLOR
            )

            await channel.send(
                content=member.mention,
                embed=embed,
                view=VoicePanel()
            )

        except discord.Forbidden:
            print("[VOCAL] Permissions insuffisantes.")

        except discord.HTTPException as error:
            print(f"[VOCAL] Erreur de création : {error}")

    # ==========================================
    # SUPPRESSION DES VOCAUX VIDES
    # ==========================================

    if before.channel and before.channel.id in temp_channels:

        channel = before.channel

        if len(channel.members) == 0:

            try:
                await channel.delete()

            except discord.NotFound:
                pass

            except discord.HTTPException as error:
                print(f"[VOCAL] Erreur suppression : {error}")

            temp_channels.pop(channel.id, None)

            cursor.execute(
                "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                (channel.id,)
            )

            db.commit()

# ==========================================
# SYSTEME AFK
# ==========================================

async def afk_mute_timer(member, channel):

    try:
        await asyncio.sleep(AFK_MUTE_DELAY)

        if member.voice and member.voice.channel == channel:

            await member.edit(
                mute=True,
                reason="Mise en sourdine automatique AFK"
            )

            print(f"[AFK] {member} mis en sourdine.")

    except asyncio.CancelledError:
        pass

    except discord.Forbidden:
        print("[AFK] Permission de sourdine manquante.")

    except discord.HTTPException as error:
        print(f"[AFK] Erreur : {error}")

    finally:
        mute_tasks.pop(member.id, None)


# ==========================================
# GESTION DES ARRIVEES ET DEPARTS
# ==========================================

WELCOME_CHANNEL_ID = 1540031920015155240
GOODBYE_CHANNEL_ID = 1540032204652941322


@bot.event
async def on_member_join(member):

    channel = member.guild.get_channel(WELCOME_CHANNEL_ID)

    if channel is None:
        return

    embed = discord.Embed(
        title="🌸 Bienvenue !",
        description=(
            f"Bienvenue {member.mention} sur le serveur !\n\n"
            "Nous sommes ravis de t'accueillir parmi nous."
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="千月 // CHIZUKI")

    try:
        await channel.send(embed=embed)
    except discord.HTTPException as error:
        print(f"[WELCOME] Erreur : {error}")


@bot.event
async def on_member_remove(member):

    channel = member.guild.get_channel(GOODBYE_CHANNEL_ID)

    if channel is None:
        return

    embed = discord.Embed(
        title="🍂 Départ d'un membre",
        description=(
            f"**{member.display_name}** a quitté le serveur."
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(text="千月 // CHIZUKI")

    try:
        await channel.send(embed=embed)
    except discord.HTTPException as error:
        print(f"[GOODBYE] Erreur : {error}")
# =====================================================
# 千月 // CHIZUKI
# SYSTEME DE SANCTIONS ET DEMANDES
# =====================================================

import datetime

# ---------- CONFIGURATION ----------

SANCTION_CHANNEL_ID = 1572625953505550376
SANCTION_REQUEST_CHANNEL_ID = 1582158064793030766

OWNER_ROLE_ID = 1524042781377691748
BOYFRIEND_ROLE_ID = 1529882190509379705
MODERATOR_ROLE_ID = 1530255238366494832

# Le rôle Chizuki est celui du bot.
# Il ne donne aucun droit de modération.

STAFF_ROLE_IDS = {
    OWNER_ROLE_ID,
    BOYFRIEND_ROLE_ID,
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
# VALIDATION DES DEMANDES
# =====================================================

class SanctionReviewView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    async def process_request(self, interaction, accepted):

        # Seuls les membres du staff peuvent décider.
        if not has_staff_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à la gestion des demandes.",
                ephemeral=True
            )

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.",
                ephemeral=True
            )

        # Recherche de la demande à partir du message.
        cursor.execute("""
            SELECT request_id, requester_id, member_id,
                   sanction_type, duration, reason, status
            FROM sanction_requests
            WHERE message_id = ?
        """, (interaction.message.id,))

        request = cursor.fetchone()

        if request is None:
            return await interaction.response.send_message(
                "❌ Demande introuvable.",
                ephemeral=True
            )

        (
            request_id,
            requester_id,
            member_id,
            sanction_type,
            duration,
            reason,
            status
        ) = request

        if status != "pending":
            return await interaction.response.send_message(
                "Cette demande a déjà été traitée.",
                ephemeral=True
            )

        if requester_id == interaction.user.id:
            return await interaction.response.send_message(
                "Tu ne peux pas valider ta propre demande.",
                ephemeral=True
            )

        # Réservation de la demande pour éviter les doubles clics.
        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'processing'
            WHERE request_id = ? AND status = 'pending'
        """, (request_id,))

        db.commit()

        if cursor.rowcount != 1:
            return await interaction.response.send_message(
                "Cette demande est déjà en cours de traitement.",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        # Refus de la demande.
        if not accepted:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'refused',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
            """, (
                interaction.user.id,
                int(datetime.datetime.now().timestamp()),
                request_id
            ))

            db.commit()

            embed = discord.Embed(
                title=f"❌ Demande de sanction · #{request_id}",
                description="Cette demande a été refusée.",
                color=discord.Color.red()
            )

            embed.add_field(
                name="Demandeur",
                value=f"<@{requester_id}>",
                inline=True
            )

            embed.add_field(
                name="Responsable",
                value=interaction.user.mention,
                inline=True
            )

            embed.add_field(
                name="Membre concerné",
                value=f"<@{member_id}>",
                inline=False
            )

            await send_sanction_log(interaction.guild, embed)

            await interaction.message.edit(
                embed=embed,
                view=None
            )

            return await interaction.followup.send(
                "Demande refusée et journalisée.",
                ephemeral=True
            )

        # Récupération du membre.
        try:
            member = interaction.guild.get_member(member_id)

            if member is None:
                member = await interaction.guild.fetch_member(member_id)

        except discord.NotFound:
            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'failed',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
            """, (
                interaction.user.id,
                int(datetime.datetime.now().timestamp()),
                request_id
            ))

            db.commit()

            return await interaction.followup.send(
                "❌ Membre introuvable. La demande n'a pas été appliquée.",
                ephemeral=True
            )

        # Protection contre les sanctions impossibles.
        if member.id == interaction.guild.owner_id or member.bot:
            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'failed'
                WHERE request_id = ?
            """, (request_id,))

            db.commit()

            return await interaction.followup.send(
                "❌ Ce membre ne peut pas être sanctionné par ce système.",
                ephemeral=True
            )

        # Application de la sanction.
    
        try:

            if sanction_type == "warn":
                # L'avertissement sera enregistré en base
                # et notifié au membre dans le bloc DM plus bas.
                pass

            elif sanction_type == "timeout":

                if duration <= 0:
                    raise ValueError("Durée du timeout invalide.")

                await member.timeout(
                    datetime.timedelta(minutes=duration),
                    reason=reason
                )

            elif sanction_type == "kick":

                await member.kick(reason=reason)

            elif sanction_type == "ban":

                await interaction.guild.ban(
                    member,
                    reason=reason,
                    delete_message_seconds=0
                )

            else:
                raise ValueError("Type de sanction inconnu.")

        except Exception as error:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'failed',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
            """, (
                interaction.user.id,
                int(datetime.datetime.now().timestamp()),
                request_id
            ))

            db.commit()

            print(f"[SANCTIONS] Échec : {error}")

            return await interaction.followup.send(
                "❌ Impossible d'appliquer la sanction. "
                "Vérifie les permissions et la hiérarchie des rôles.",
                ephemeral=True
            )

        # Enregistrement de la sanction appliquée.
        now = int(datetime.datetime.now().timestamp())

        cursor.execute("""
            INSERT INTO sanctions (
                request_id,
                guild_id,
                member_id,
                moderator_id,
                sanction_type,
                duration,
                reason,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request_id,
            interaction.guild.id,
            member_id,
            interaction.user.id,
            sanction_type,
            duration,
            reason,
            now
        ))

        sanction_id = cursor.lastrowid

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'accepted',
                reviewer_id = ?,
                processed_at = ?
            WHERE request_id = ?
        """, (
            interaction.user.id,
            now,
            request_id
        ))

        db.commit()

        # Notification privée du membre.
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
                value=format_duration(duration),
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

            await member.send(embed=dm_embed)

        except discord.Forbidden:
            print("[SANCTIONS] DM impossible pour ce membre.")

        # Journal final.
        log_embed = discord.Embed(
            title=f"🔨 Sanction appliquée · #{sanction_id}",
            color=COLOR
        )

        log_embed.add_field(
            name="Demandeur",
            value=f"<@{requester_id}>",
            inline=True
        )

        log_embed.add_field(
            name="Responsable",
            value=interaction.user.mention,
            inline=True
        )

        log_embed.add_field(
            name="Membre",
            value=f"<@{member_id}> (`{member_id}`)",
            inline=False
        )

        log_embed.add_field(
            name="Sanction",
            value=sanction_name(sanction_type),
            inline=True
        )

        log_embed.add_field(
            name="Durée",
            value=format_duration(duration),
            inline=True
        )

        log_embed.add_field(
            name="Raison",
            value=reason,
            inline=False
        )

        log_embed.set_footer(
            text=f"Demande #{request_id} • Traitée une seule fois"
        )

        await send_sanction_log(
            interaction.guild,
            log_embed
        )

        await interaction.message.edit(
            embed=log_embed,
            view=None
        )

        await interaction.followup.send(
            f"✅ Sanction appliquée. Dossier #{sanction_id}.",
            ephemeral=True
        )

    @discord.ui.button(
        label="Accepter",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:sanction_accept"
    )
    async def accept(self, interaction, button):

        await self.process_request(interaction, True)

    @discord.ui.button(
        label="Refuser",
        emoji="❌",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:sanction_refuse"
    )
    async def refuse(self, interaction, button):

        await self.process_request(interaction, False)

# =====================================================
# COMMANDE : DEMANDE DE SANCTION
# =====================================================

@bot.tree.command(
    name="demande-sanction",
    description="Créer une demande de sanction pour un membre"
)
@app_commands.choices(sanction=[
    app_commands.Choice(name="Avertissement", value="warn"),
    app_commands.Choice(name="Mute / Timeout", value="timeout"),
    app_commands.Choice(name="Expulsion", value="kick"),
    app_commands.Choice(name="Bannissement", value="ban")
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
            "❌ Tu ne peux pas demander cette sanction pour toi-même ou pour un bot.",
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

    request_channel = interaction.guild.get_channel(
        SANCTION_REQUEST_CHANNEL_ID
    )

    if request_channel is None:
        return await interaction.response.send_message(
            "❌ Le salon des demandes est introuvable.",
            ephemeral=True
        )

    now = int(datetime.datetime.now().timestamp())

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
        interaction.guild.id,
        interaction.user.id,
        membre.id,
        sanction_type,
        duree_minutes,
        raison.strip(),
        now
    ))

    request_id = cursor.lastrowid
    db.commit()

    embed = discord.Embed(
        title=f"🔨 Demande de sanction · #{request_id}",
        description="Une demande attend la décision d'un membre du staff.",
        color=COLOR
    )

    embed.add_field(
        name="Demandeur",
        value=interaction.user.mention,
        inline=True
    )

    embed.add_field(
        name="Membre",
        value=f"{membre.mention} (`{membre.id}`)",
        inline=False
    )

    embed.add_field(
        name="Sanction demandée",
        value=sanction_name(sanction_type),
        inline=True
    )

    embed.add_field(
        name="Durée",
        value=format_duration(duree_minutes),
        inline=True
    )

    embed.add_field(
        name="Raison",
        value=raison.strip(),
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

    try:
        message = await request_channel.send(
            embed=embed,
            view=SanctionReviewView()
        )

    except discord.HTTPException:
        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'failed'
            WHERE request_id = ?
        """, (request_id,))
        db.commit()

        return await interaction.response.send_message(
            "❌ Impossible d'envoyer la demande dans le salon prévu.",
            ephemeral=True
        )

    cursor.execute("""
        UPDATE sanction_requests
        SET message_id = ?
        WHERE request_id = ?
    """, (message.id, request_id))

    db.commit()

    await interaction.response.send_message(
        f"✅ Ta demande **#{request_id}** a été envoyée "
        f"dans {request_channel.mention}.",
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
                    f"**Durée :** {format_duration(duration)}\n"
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
# PANNEAU COMPLET DES SANCTIONS
# =====================================================

# ---------- CONFIGURATION ----------

SANCTION_BANNER_URL = (
    "https://raw.githubusercontent.com/"
    "zxhanak0/Chizuki/main/sanction.png"
)


def has_sanction_panel_access(member):
    if not isinstance(member, discord.Member):
        return False

    if member.guild_permissions.administrator:
        return True

    return any(
        role.id in STAFF_ROLE_IDS
        for role in member.roles
    )


# ---------- NOTES CONFIDENTIELLES ----------

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanction_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    note TEXT NOT NULL,
    created_at INTEGER NOT NULL
)
""")

db.commit()


# =====================================================
# CREATION DE LA FICHE MEMBRE
# =====================================================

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

    guild = interaction.guild

    cursor.execute("""
        SELECT COUNT(*)
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
    """, (guild.id, member.id))

    sanction_count = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*)
        FROM sanction_requests
        WHERE guild_id = ?
        AND member_id = ?
        AND status = 'pending'
    """, (guild.id, member.id))

    pending_count = cursor.fetchone()[0]

    cursor.execute("""
        SELECT sanction_id, sanction_type, duration,
               reason, moderator_id, created_at
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
        ORDER BY sanction_id DESC
        LIMIT 5
    """, (guild.id, member.id))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="⚖️ DOSSIER DE SANCTION",
        description=(
            f"**Membre :** {member.mention}\n"
            f"**Identifiant :** `{member.id}`\n\n"
            f"**Compte créé :** "
            f"<t:{int(member.created_at.timestamp())}:D>\n"
            f"**Arrivée sur le serveur :** "
            f"{f'<t:{int(member.joined_at.timestamp())}:D>' if member.joined_at else 'Inconnue'}"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_image(url=SANCTION_BANNER_URL)

    embed.add_field(
        name="⚠️ Sanctions",
        value=f"**{sanction_count}**",
        inline=True
    )

    embed.add_field(
        name="📨 Demandes en attente",
        value=f"**{pending_count}**",
        inline=True
    )

    if not results:
        embed.add_field(
            name="📁 Historique",
            value="Aucune sanction enregistrée.",
            inline=False
        )
    else:
        history = []

        for sanction_id, sanction_type, duration, reason, moderator_id, created_at in results:
            history.append(
                f"**#{sanction_id} · {sanction_name(sanction_type)}**\n"
                f"Motif : {reason[:150]}\n"
                f"Durée : {format_duration(duration)}\n"
                f"Responsable : <@{moderator_id}>\n"
                f"Date : <t:{created_at}:d>"
            )

        embed.add_field(
            name="📁 Dernières sanctions",
            value="\n\n".join(history),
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


# =====================================================
# MODALE DES SANCTIONS DIRECTES
# =====================================================

class SanctionActionModal(discord.ui.Modal):

    reason = discord.ui.TextInput(
        label="Motif de la sanction",
        placeholder="Explique la raison de cette action...",
        style=discord.TextStyle.paragraph,
        max_length=400
    )

    duration = discord.ui.TextInput(
        label="Durée du mute en minutes",
        placeholder="Exemple : 60",
        required=False,
        max_length=6
    )

    def __init__(self, member_id, action):
        super().__init__(title="Gestion des sanctions")
        self.member_id = member_id
        self.action = action

    async def on_submit(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Accès refusé.",
                ephemeral=True
            )

        guild = interaction.guild

        if guild is None:
            return await interaction.response.send_message(
                "Action impossible en message privé.",
                ephemeral=True
            )

        member = guild.get_member(self.member_id)

        if member is None:
            return await interaction.response.send_message(
                "❌ Ce membre n'est plus sur le serveur.",
                ephemeral=True
            )

        reason = self.reason.value.strip()

        if not reason:
            return await interaction.response.send_message(
                "❌ Le motif est obligatoire.",
                ephemeral=True
            )

        if member.id == guild.owner_id or member.bot:
            return await interaction.response.send_message(
                "❌ Ce membre ne peut pas être sanctionné.",
                ephemeral=True
            )

        duration = 0

        if self.action == "timeout":
            try:
                duration = int(self.duration.value)

                if duration < 1 or duration > 40320:
                    raise ValueError

            except (ValueError, TypeError):
                return await interaction.response.send_message(
                    "❌ Entre une durée entre 1 et 40320 minutes.",
                    ephemeral=True
                )

        await interaction.response.defer(ephemeral=True)

        try:
            if self.action == "warn":
                pass

            elif self.action == "timeout":
                await member.timeout(
                    datetime.timedelta(minutes=duration),
                    reason=reason
                )

            elif self.action == "kick":
                await member.kick(reason=reason)

            elif self.action == "ban":
                await guild.ban(
                    member,
                    reason=reason,
                    delete_message_seconds=0
                )

            else:
                return await interaction.followup.send(
                    "Action inconnue.",
                    ephemeral=True
                )

        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ Chizuki n'a pas les permissions nécessaires. "
                "Vérifie la hiérarchie des rôles.",
                ephemeral=True
            )

        except discord.HTTPException as error:
            print(f"[SANCTIONS] Erreur : {error}")

            return await interaction.followup.send(
                "❌ Impossible d'appliquer cette sanction.",
                ephemeral=True
            )

        now = int(datetime.datetime.now().timestamp())

        cursor.execute("""
            INSERT INTO sanction_requests (
                guild_id, requester_id, member_id,
                sanction_type, duration, reason,
                status, reviewer_id, created_at, processed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'accepted', ?, ?, ?)
        """, (
            guild.id,
            interaction.user.id,
            member.id,
            self.action,
            duration,
            reason,
            interaction.user.id,
            now,
            now
        ))

        request_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO sanctions (
                request_id, guild_id, member_id,
                moderator_id, sanction_type,
                duration, reason, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request_id,
            guild.id,
            member.id,
            interaction.user.id,
            self.action,
            duration,
            reason,
            now
        ))

        sanction_id = cursor.lastrowid
        db.commit()

        # Notification privée
        try:
            dm_embed = discord.Embed(
                title="千月 // Notification de sanction",
                description=(
                    f"Une sanction a été appliquée sur "
                    f"**{guild.name}**."
                ),
                color=COLOR
            )

            dm_embed.add_field(
                name="Sanction",
                value=sanction_name(self.action),
                inline=True
            )

            dm_embed.add_field(
                name="Durée",
                value=format_duration(duration),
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

            await member.send(embed=dm_embed)

        except discord.Forbidden:
            print("[SANCTIONS] DM impossible.")

        # Journalisation
        log_embed = discord.Embed(
            title=f"🔨 Sanction appliquée • #{sanction_id}",
            color=COLOR
        )

        log_embed.add_field(
            name="Membre",
            value=f"{member.mention} (`{member.id}`)",
            inline=False
        )

        log_embed.add_field(
            name="Responsable",
            value=interaction.user.mention,
            inline=True
        )

        log_embed.add_field(
            name="Sanction",
            value=sanction_name(self.action),
            inline=True
        )

        log_embed.add_field(
            name="Motif",
            value=reason,
            inline=False
        )

        await send_sanction_log(guild, log_embed)

        await interaction.followup.send(
            f"✅ Sanction appliquée. Dossier **#{sanction_id}**.",
            ephemeral=True
        )


# =====================================================
# MODALE DES NOTES
# =====================================================

class SanctionNoteModal(discord.ui.Modal):

    note = discord.ui.TextInput(
        label="Note confidentielle",
        placeholder="Écris une note concernant ce membre...",
        style=discord.TextStyle.paragraph,
        max_length=1000
    )

    def __init__(self, member_id):
        super().__init__(title="Ajouter une note")
        self.member_id = member_id

    async def on_submit(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Accès refusé.",
                ephemeral=True
            )

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Action impossible en message privé.",
                ephemeral=True
            )

        note = self.note.value.strip()

        if not note:
            return await interaction.response.send_message(
                "❌ La note ne peut pas être vide.",
                ephemeral=True
            )

        now = int(datetime.datetime.now().timestamp())

        cursor.execute("""
            INSERT INTO sanction_notes (
                guild_id, member_id, moderator_id,
                note, created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            interaction.guild.id,
            self.member_id,
            interaction.user.id,
            note,
            now
        ))

        db.commit()

        await interaction.response.send_message(
            "📝 Note confidentielle enregistrée.",
            ephemeral=True
        )


# =====================================================
# MENU PLUS D'ACTIONS
# =====================================================

class SanctionMoreActions(discord.ui.Select):

    def __init__(self, member_id):
        self.member_id = member_id

        options = [
            discord.SelectOption(
                label="Expulser le membre",
                value="kick",
                emoji="👢"
            ),
            discord.SelectOption(
                label="Consulter les notes",
                value="notes",
                emoji="📝"
            )
        ]

        super().__init__(
            placeholder="Plus d'actions...",
            min_values=1,
            max_values=1,
            options=options,
            row=1
        )

    async def callback(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Accès refusé.",
                ephemeral=True
            )

        action = self.values[0]

        if action == "kick":
            return await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "kick")
            )

        if action == "notes":

            cursor.execute("""
                SELECT note, moderator_id, created_at
                FROM sanction_notes
                WHERE guild_id = ? AND member_id = ?
                ORDER BY note_id DESC
                LIMIT 10
            """, (
                interaction.guild.id,
                self.member_id
            ))

            results = cursor.fetchall()

            embed = discord.Embed(
                title="📝 NOTES CONFIDENTIELLES",
                color=COLOR
            )

            if not results:
                embed.description = "Aucune note enregistrée."
            else:
                for note, moderator_id, created_at in results:
                    embed.add_field(
                        name=f"Note • <@{moderator_id}>",
                        value=(
                            f"{note[:900]}\n"
                            f"<t:{created_at}:F>"
                        ),
                        inline=False
                    )

            await interaction.response.send_message(
                embed=embed,
                ephemeral=True
            )


# =====================================================
# BOUTONS DU DOSSIER MEMBRE
# =====================================================

class SanctionFileView(discord.ui.View):

    def __init__(self, member_id):
        super().__init__(timeout=300)
        self.member_id = member_id
        self.add_item(SanctionMoreActions(member_id))

    async def action_check(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce dossier.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Warn",
        emoji="⚠️",
        style=discord.ButtonStyle.primary,
        row=0
    )
    async def warn(self, interaction, button):
        if await self.action_check(interaction):
            await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "warn")
            )

    @discord.ui.button(
        label="Mute",
        emoji="🔇",
        style=discord.ButtonStyle.primary,
        row=0
    )
    async def mute(self, interaction, button):
        if await self.action_check(interaction):
            await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "timeout")
            )

    @discord.ui.button(
        label="Ban",
        emoji="🔨",
        style=discord.ButtonStyle.danger,
        row=0
    )
    async def ban(self, interaction, button):
        if await self.action_check(interaction):
            await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "ban")
            )

    @discord.ui.button(
        label="Note",
        emoji="📝",
        style=discord.ButtonStyle.secondary,
        row=0
    )
    async def note(self, interaction, button):
        if await self.action_check(interaction):
            await interaction.response.send_modal(
                SanctionNoteModal(self.member_id)
            )


# =====================================================
# RECHERCHE PAR IDENTIFIANT
# =====================================================

class SanctionSearchModal(discord.ui.Modal):

    member_id = discord.ui.TextInput(
        label="Identifiant Discord du membre",
        placeholder="123456789012345678",
        max_length=20
    )

    def __init__(self):
        super().__init__(title="Rechercher un membre")

    async def on_submit(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Accès refusé.",
                ephemeral=True
            )

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Action impossible en message privé.",
                ephemeral=True
            )

        try:
            target_id = int(self.member_id.value.strip())
        except ValueError:
            return await interaction.response.send_message(
                "❌ Identifiant invalide.",
                ephemeral=True
            )

        try:
            member = interaction.guild.get_member(target_id)

            if member is None:
                member = await interaction.guild.fetch_member(target_id)

        except discord.NotFound:
            return await interaction.response.send_message(
                "❌ Aucun membre trouvé.",
                ephemeral=True
            )

        except discord.HTTPException:
            return await interaction.response.send_message(
                "❌ Impossible de rechercher ce membre.",
                ephemeral=True
            )

        await show_sanction_file(interaction, member)


# =====================================================
# SELECTION D'UN MEMBRE
# =====================================================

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
                "❌ Accès refusé.",
                ephemeral=True
            )

        member = self.values[0]

        if not isinstance(member, discord.Member):
            return await interaction.response.send_message(
                "❌ Membre introuvable sur le serveur.",
                ephemeral=True
            )

        await show_sanction_file(interaction, member)


# =====================================================
# PANNEAU PRINCIPAL
# =====================================================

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


# =====================================================
# COMMANDE /PANEL-SANCTIONS
# =====================================================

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

    if interaction.guild is None or interaction.channel is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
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
            "Consulte son historique et ses informations.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🔒 Les dossiers sont réservés au staff autorisé."
        ),
        color=COLOR
    )

    embed.set_footer(
        text="千月 // CHIZUKI • Gestion des sanctions"
    )

    embed.set_image(url=SANCTION_BANNER_URL)

    await interaction.response.defer(ephemeral=True)

    cursor.execute("""
        SELECT channel_id, message_id
        FROM permanent_panels
        WHERE panel_name = ?
    """, ("sanctions",))

    panel_data = cursor.fetchone()
    message = None

    if panel_data and panel_data[0] == interaction.channel.id:
        try:
            message = await interaction.channel.fetch_message(
                panel_data[1]
            )

            await message.edit(
                embed=embed,
                view=SanctionPanelView()
            )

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
    """, (
        "sanctions",
        interaction.channel.id,
        message.id
    ))

    db.commit()

    await interaction.followup.send(
        "✅ Le panneau des sanctions est installé ou actualisé.",
        ephemeral=True
    )


# =====================================================
# LANCEMENT DU BOT
# =====================================================

bot.run(TOKEN)
