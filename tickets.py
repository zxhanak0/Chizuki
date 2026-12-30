import asyncio
import datetime
import re
import sqlite3

import discord
from discord import app_commands

SUPPORT_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/support.png"
TICKET_LIMIT_PER_MEMBER = 2
TICKET_CATEGORY_NAME = "🎫 SUPPORT ・ TICKETS"

TICKET_TYPES = {
    "support": ("⚙️", "Aide / Support"),
    "partenariat": ("🤝", "Partenariat"),
    "signalement": ("🚨", "Signalement"),
}


def setup_ticket_system(bot, db, cursor, staff_role_ids=None, color=discord.Color.red()):
    """
    Installe le système de tickets Chizuki.

    Multi-serveurs :
    - les rôles staff sont enregistrés séparément pour chaque serveur ;
    - les panneaux sont enregistrés séparément pour chaque serveur ;
    - les tickets sont toujours associés à leur guild_id ;
    - /config-tickets permet de modifier les rôles autorisés à gérer les tickets.

    staff_role_ids est conservé pour compatibilité avec l'ancien bot.
    Il sert uniquement de valeur de départ pour les serveurs qui n'ont pas encore
    configuré leurs rôles. La configuration enregistrée par serveur est prioritaire.
    """

    fallback_staff_role_ids = {
        int(role_id) for role_id in (staff_role_ids or []) if str(role_id).isdigit()
    }

    # Les nouvelles tables sont indépendantes des anciennes tables du bot.
    # Cela évite de casser permanent_panels ou les données déjà présentes.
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

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ticket_config (
            guild_id INTEGER PRIMARY KEY,
            staff_role_ids TEXT NOT NULL DEFAULT '',
            category_id INTEGER,
            updated_at INTEGER NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ticket_panels (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )
    """)
    db.commit()

    def now_ts():
        return int(datetime.datetime.now(datetime.timezone.utc).timestamp())

    def get_staff_role_ids(guild_id):
        cursor.execute(
            "SELECT staff_role_ids FROM ticket_config WHERE guild_id = ?",
            (guild_id,)
        )
        row = cursor.fetchone()
        if row is None:
            return set(fallback_staff_role_ids)

        raw = row[0] or ""
        result = set()
        for item in raw.split(","):
            item = item.strip()
            if item.isdigit():
                result.add(int(item))
        return result

    def save_staff_role_ids(guild_id, role_ids):
        role_ids = sorted({int(role_id) for role_id in role_ids})
        cursor.execute("""
            INSERT INTO ticket_config (guild_id, staff_role_ids, category_id, updated_at)
            VALUES (?, ?, NULL, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                staff_role_ids = excluded.staff_role_ids,
                updated_at = excluded.updated_at
        """, (guild_id, ",".join(map(str, role_ids)), now_ts()))
        db.commit()

    def is_staff(member):
        if not isinstance(member, discord.Member):
            return False
        if member.guild_permissions.administrator or member.id == member.guild.owner_id:
            return True
        configured_ids = get_staff_role_ids(member.guild.id)
        return any(role.id in configured_ids for role in member.roles)

    def make_embed(title, description):
        return discord.Embed(title=title, description=description, color=color)

    def get_ticket(channel_id):
        cursor.execute("""
            SELECT ticket_id, guild_id, user_id, category, status, claimed_by
            FROM tickets
            WHERE channel_id = ?
        """, (channel_id,))
        return cursor.fetchone()

    def get_ticket_category(guild):
        cursor.execute(
            "SELECT category_id FROM ticket_config WHERE guild_id = ?",
            (guild.id,)
        )
        row = cursor.fetchone()
        if row and row[0]:
            category = guild.get_channel(row[0])
            if isinstance(category, discord.CategoryChannel):
                return category
        return discord.utils.get(guild.categories, name=TICKET_CATEGORY_NAME)

    async def ensure_ticket_category(guild):
        category = get_ticket_category(guild)
        if category is not None:
            return category

        category = await guild.create_category(TICKET_CATEGORY_NAME)
        cursor.execute("""
            INSERT INTO ticket_config (guild_id, staff_role_ids, category_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                category_id = excluded.category_id,
                updated_at = excluded.updated_at
        """, (
            guild.id,
            ",".join(map(str, sorted(get_staff_role_ids(guild.id)))),
            category.id,
            now_ts()
        ))
        db.commit()
        return category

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

        async def on_submit(self, interaction: discord.Interaction):
            guild = interaction.guild
            if guild is None:
                return await interaction.response.send_message(
                    "Ce formulaire doit être utilisé sur un serveur.",
                    ephemeral=True
                )

            cursor.execute("""
                SELECT COUNT(*)
                FROM tickets
                WHERE guild_id = ? AND user_id = ? AND status = 'open'
            """, (guild.id, interaction.user.id))
            if cursor.fetchone()[0] >= TICKET_LIMIT_PER_MEMBER:
                return await interaction.response.send_message(
                    f"Tu as déjà {TICKET_LIMIT_PER_MEMBER} tickets ouverts sur ce serveur.",
                    ephemeral=True
                )

            await interaction.response.defer(ephemeral=True, thinking=True)

            channel = None
            try:
                category = await ensure_ticket_category(guild)
                bot_member = guild.me or guild.get_member(bot.user.id)

                overwrites = {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    interaction.user: discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True,
                        attach_files=True,
                        embed_links=True
                    ),
                }

                if bot_member:
                    overwrites[bot_member] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True,
                        manage_channels=True,
                        manage_messages=True,
                        embed_links=True,
                        attach_files=True
                    )

                # Les rôles du staff sont configurés indépendamment sur chaque serveur.
                for role_id in get_staff_role_ids(guild.id):
                    role = guild.get_role(role_id)
                    if role is not None:
                        overwrites[role] = discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=False,
                            read_message_history=True,
                            attach_files=False,
                            embed_links=False
                        )

                safe_name = re.sub(r"[^a-z0-9-]", "-", interaction.user.name.lower())
                safe_name = re.sub(r"-+", "-", safe_name).strip("-")[:24] or "membre"
                emoji, _ = TICKET_TYPES[self.ticket_type]
                stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H%M")

                channel = await guild.create_text_channel(
                    name=f"{emoji}-{self.ticket_type}-{safe_name}-{stamp}",
                    category=category,
                    overwrites=overwrites,
                    topic=f"Ticket {self.ticket_type} | Auteur: {interaction.user.id}"
                )

                created_at = now_ts()
                cursor.execute("""
                    INSERT INTO tickets
                    (guild_id, channel_id, user_id, category, status, created_at)
                    VALUES (?, ?, ?, ?, 'open', ?)
                """, (
                    guild.id,
                    channel.id,
                    interaction.user.id,
                    self.ticket_type,
                    created_at
                ))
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
                info.add_field(
                    name="Statut",
                    value="🟠 En attente de prise en charge",
                    inline=False
                )
                info.set_footer(text="千月 // CHIZUKI • Support")

                await channel.send(
                    content=interaction.user.mention,
                    embeds=[banner, info],
                    view=TicketControls()
                )
                await interaction.followup.send(
                    f"Ton ticket a été créé : {channel.mention}",
                    ephemeral=True
                )

            except discord.Forbidden:
                if channel:
                    try:
                        await channel.delete(reason="Échec de création du ticket")
                    except discord.HTTPException:
                        pass
                await interaction.followup.send(
                    "Chizuki n'a pas les permissions nécessaires. Vérifie notamment "
                    "**Gérer les salons**, **Voir les salons** et **Envoyer des messages**.",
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
            label="Aide / Support",
            emoji="⚙️",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:support"
        )
        async def support(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.send_modal(TicketForm("support"))

        @discord.ui.button(
            label="Partenariat",
            emoji="🤝",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:partenariat"
        )
        async def partnership(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.send_modal(TicketForm("partenariat"))

        @discord.ui.button(
            label="Signalement",
            emoji="🚨",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:new:signalement"
        )
        async def report(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.send_modal(TicketForm("signalement"))

    class TicketControls(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Prendre en charge",
            emoji="🙋",
            style=discord.ButtonStyle.success,
            custom_id="chizuki:tickets:claim"
        )
        async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff configuré de ce serveur.",
                    ephemeral=True
                )

            row = get_ticket(interaction.channel_id)
            if not row or row[1] != interaction.guild_id or row[4] != "open":
                return await interaction.response.send_message(
                    "Ce ticket n'est pas ouvert ou n'appartient pas à ce serveur.",
                    ephemeral=True
                )

            if row[5] and row[5] != interaction.user.id:
                return await interaction.response.send_message(
                    f"Déjà pris en charge par <@{row[5]}>.",
                    ephemeral=True
                )

            try:
                await interaction.channel.set_permissions(
                    interaction.user,
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True
                )
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "Je n'ai pas la permission de modifier les accès de ce ticket.",
                    ephemeral=True
                )

            cursor.execute(
                "UPDATE tickets SET claimed_by = ? WHERE channel_id = ? AND guild_id = ?",
                (interaction.user.id, interaction.channel_id, interaction.guild_id)
            )
            db.commit()
            await interaction.response.send_message(
                f"🙋 Ticket pris en charge par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Libérer",
            emoji="↩️",
            style=discord.ButtonStyle.secondary,
            custom_id="chizuki:tickets:release"
        )
        async def release(self, interaction: discord.Interaction, button: discord.ui.Button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff configuré de ce serveur.",
                    ephemeral=True
                )

            row = get_ticket(interaction.channel_id)
            if not row or row[1] != interaction.guild_id:
                return await interaction.response.send_message(
                    "Ticket introuvable.",
                    ephemeral=True
                )
            if row[5] != interaction.user.id and not interaction.user.guild_permissions.administrator:
                return await interaction.response.send_message(
                    "Seul le responsable ou un administrateur peut libérer ce ticket.",
                    ephemeral=True
                )

            try:
                await interaction.channel.set_permissions(interaction.user, overwrite=None)
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "Je n'ai pas la permission de modifier les accès de ce ticket.",
                    ephemeral=True
                )

            cursor.execute(
                "UPDATE tickets SET claimed_by = NULL WHERE channel_id = ? AND guild_id = ?",
                (interaction.channel_id, interaction.guild_id)
            )
            db.commit()
            await interaction.response.send_message(
                "Le ticket est de nouveau en attente. Le staff ne peut plus y écrire."
            )

        @discord.ui.button(
            label="Fermer",
            emoji="🔒",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:close"
        )
        async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
            row = get_ticket(interaction.channel_id)
            if not row or row[1] != interaction.guild_id or row[4] != "open":
                return await interaction.response.send_message(
                    "Ticket déjà fermé ou introuvable.",
                    ephemeral=True
                )

            if interaction.user.id != row[2] and not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Seul l'auteur ou le staff peut fermer ce ticket.",
                    ephemeral=True
                )

            cursor.execute("""
                UPDATE tickets
                SET status = 'closed', closed_at = ?
                WHERE channel_id = ? AND guild_id = ?
            """, (now_ts(), interaction.channel_id, interaction.guild_id))
            db.commit()

            member = interaction.guild.get_member(row[2])
            try:
                if member:
                    await interaction.channel.set_permissions(
                        member,
                        view_channel=True,
                        send_messages=False,
                        read_message_history=True
                    )
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "Le ticket a été fermé dans la base, mais je n'ai pas pu modifier "
                    "les permissions du salon.",
                    ephemeral=True
                )

            await interaction.response.send_message(
                f"🔒 Ticket fermé par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Supprimer",
            emoji="🗑️",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:delete"
        )
        async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff configuré de ce serveur.",
                    ephemeral=True
                )

            row = get_ticket(interaction.channel_id)
            if not row or row[1] != interaction.guild_id:
                return await interaction.response.send_message(
                    "Ticket introuvable.",
                    ephemeral=True
                )

            await interaction.response.send_message(
                "Suppression du salon dans 3 secondes.",
                ephemeral=True
            )
            await asyncio.sleep(3)
            try:
                await interaction.channel.delete(
                    reason=f"Ticket supprimé par {interaction.user}"
                )
            except discord.Forbidden:
                pass

    class TicketRoleSelect(discord.ui.RoleSelect):
        def __init__(self, guild_id: int):
            super().__init__(
                placeholder="Choisir les rôles autorisés à gérer les tickets",
                min_values=0,
                max_values=25,
                custom_id="chizuki:tickets:config:roles"
            )
            self.guild_id = guild_id

        async def callback(self, interaction: discord.Interaction):
            if interaction.guild_id != self.guild_id:
                return await interaction.response.send_message(
                    "Cette configuration appartient à un autre serveur.",
                    ephemeral=True
                )

            if not interaction.user.guild_permissions.administrator:
                return await interaction.response.send_message(
                    "Seuls les administrateurs peuvent modifier cette configuration.",
                    ephemeral=True
                )

            role_ids = {
                role.id for role in self.values
                if role != interaction.guild.default_role and not role.managed
            }

            save_staff_role_ids(self.guild_id, role_ids)

            if role_ids:
                mentions = ", ".join(
                    f"<@&{role_id}>" for role_id in sorted(role_ids)
                )
                description = f"Rôles autorisés à gérer les tickets : {mentions}"
            else:
                description = (
                    "Aucun rôle staff n'est sélectionné. Les administrateurs et "
                    "le propriétaire du serveur conservent toujours l'accès."
                )

            await interaction.response.edit_message(
                embed=make_embed(
                    "⚙️ Configuration des tickets enregistrée",
                    description
                ),
                view=self.view
            )

    class TicketRoleConfigView(discord.ui.View):
        def __init__(self, guild_id):
            super().__init__(timeout=300)
            self.guild_id = guild_id
            self.add_item(TicketRoleSelect(guild_id))

    # Les vues persistantes sont enregistrées au démarrage.
    bot.add_view(TicketPanel())
    bot.add_view(TicketControls())

    @bot.tree.command(
        name="config-tickets",
        description="Configurer les rôles autorisés à gérer les tickets"
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def config_tickets(interaction: discord.Interaction):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Seuls les administrateurs peuvent configurer les tickets.",
                ephemeral=True
            )

        current_ids = get_staff_role_ids(interaction.guild_id)
        role_mentions = ", ".join(
            f"<@&{role_id}>"
            for role_id in sorted(current_ids)
            if interaction.guild.get_role(role_id)
        ) or "Aucun rôle configuré"

        embed = make_embed(
            "⚙️ Configuration des tickets",
            "Sélectionne les rôles qui pourront prendre en charge, libérer et supprimer "
            "les tickets.\n\n"
            f"**Configuration actuelle :** {role_mentions}\n\n"
            "Le propriétaire du serveur et les administrateurs gardent toujours "
            "les permissions de gestion."
        )
        await interaction.response.send_message(
            embed=embed,
            view=TicketRoleConfigView(interaction.guild_id),
            ephemeral=True
        )

    @bot.tree.command(
        name="panel-tickets",
        description="Installer ou actualiser le panneau de tickets"
    )
    @app_commands.guild_only()
    async def panel_tickets(interaction: discord.Interaction):
        if interaction.guild is None or interaction.channel is None:
            return await interaction.response.send_message(
                "Commande utilisable uniquement sur un serveur.",
                ephemeral=True
            )

        if not is_staff(interaction.user):
            return await interaction.response.send_message(
                "Installation réservée au staff configuré de ce serveur.",
                ephemeral=True
            )

        embed = make_embed(
            "🛡️ Signalement & aide",
            "Choisis une catégorie. Un formulaire s'ouvrira avant la création de ton salon privé.\n\n"
            "⚙️ **Aide / Support**\nUne question ou un problème.\n\n"
            "🤝 **Partenariat**\nProposer un partenariat.\n\n"
            "🚨 **Signalement**\nSignaler un membre ou un comportement.\n\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        embed.set_footer(
            text=f"{TICKET_LIMIT_PER_MEMBER} tickets ouverts maximum par membre"
        )
        banner = discord.Embed(color=color)
        banner.set_image(url=SUPPORT_BANNER_URL)

        await interaction.response.defer(ephemeral=True, thinking=True)

        cursor.execute(
            "SELECT channel_id, message_id FROM ticket_panels WHERE guild_id = ?",
            (interaction.guild.id,)
        )
        saved = cursor.fetchone()
        message = None

        if saved and saved[0] == interaction.channel.id:
            try:
                message = await interaction.channel.fetch_message(saved[1])
                await message.edit(embeds=[banner, embed], view=TicketPanel())
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = None

        if message is None:
            message = await interaction.channel.send(
                embeds=[banner, embed],
                view=TicketPanel()
            )

        cursor.execute("""
            INSERT INTO ticket_panels (guild_id, channel_id, message_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = excluded.updated_at
        """, (interaction.guild.id, interaction.channel.id, message.id, now_ts()))
        db.commit()

        await interaction.followup.send(
            "Panneau de tickets installé ou actualisé sur ce serveur.",
            ephemeral=True
        )

    return panel_tickets
