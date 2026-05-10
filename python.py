import os
from dotenv import load_dotenv
load_dotenv()

TOKEN = os.getenv('DISCORD_TOKEN')
OWNER_ID = os.getenv('OWNER_ID')
try:
    OWNER_ID = int(OWNER_ID) if OWNER_ID else None
except ValueError:
    OWNER_ID = None

import discord
from discord.ext import commands
import json
import asyncio
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

DEFAULT_PREFIX = os.getenv('DEFAULT_PREFIX', '!')
DASHBOARD_HOST = os.getenv('DASHBOARD_HOST', 'localhost')
DASHBOARD_PORT = int(os.getenv('DASHBOARD_PORT', '8080'))
PREMIUM_DASHBOARD_URL = os.getenv('PREMIUM_DASHBOARD_URL', f'http://localhost:{DASHBOARD_PORT}')
CLOUDFLARE_TUNNEL_URL = os.getenv('CLOUDFLARE_TUNNEL_URL')
DASHBOARD_URL = CLOUDFLARE_TUNNEL_URL or PREMIUM_DASHBOARD_URL

intents = discord.Intents.default()
intents.message_content = True
intents.presences = True
intents.guilds = True
intents.members = True

def get_prefix(bot, message):
    if message.guild:
        return commands.when_mentioned_or(
            stock.get('prefixes', {}).get(str(message.guild.id), DEFAULT_PREFIX)
        )(bot, message)
    return commands.when_mentioned_or(DEFAULT_PREFIX)(bot, message)

bot = commands.Bot(command_prefix=get_prefix, owner_id=OWNER_ID, intents=intents, help_command=None)

STOCK_FILE = 'stock.txt'
BOOSTER_ROLE_NAME = os.getenv('BOOSTER_ROLE_NAME', 'Booster')
PREMIUM_ROLE_NAME = os.getenv('PREMIUM_ROLE_NAME', 'Premium')
FREE_ROLE_NAME = os.getenv('FREE_ROLE_NAME', 'Free')

CATEGORY_ALIASES = {
    'free': 'normal',
}
CATEGORY_SUBCATEGORIES = {
    'premium': ['default', 'nitro_promo', 'nfa', 'xgpu', 'crunchyroll'],
    'normal': ['default', 'crunchyroll', 'mcnfa'],
    'booster': ['default', 'nfa', 'xgpu'],
}

SUBCATEGORY_ALIASES = {
    'nitro': 'nitro_promo',
    'nitro_promo': 'nitro_promo',
    'nfa': 'nfa',
    'xgpu': 'xgpu',
    'crunchyroll': 'crunchyroll',
    'mcnfa': 'mcnfa',
}

DEFAULT_STOCK_TEMPLATE = {
    'premium': {sub: [] for sub in CATEGORY_SUBCATEGORIES['premium']},
    'normal': {sub: [] for sub in CATEGORY_SUBCATEGORIES['normal']},
    'booster': {sub: [] for sub in CATEGORY_SUBCATEGORIES['booster']},
    'auth': [],
    'required_status': None,
    'prefixes': {},
    'reaction_roles': {},
}

def normalize_category(category):
    category = category.lower()
    category = CATEGORY_ALIASES.get(category, category)
    return category if category in CATEGORY_SUBCATEGORIES else None


def normalize_subcategory(category, subcategory):
    if not subcategory:
        return 'default'
    subcategory = subcategory.lower()
    normalized = SUBCATEGORY_ALIASES.get(subcategory)
    if normalized and normalized in CATEGORY_SUBCATEGORIES.get(category, []):
        return normalized
    return None


def ensure_stock_structure(data):
    if not isinstance(data, dict):
        return DEFAULT_STOCK_TEMPLATE.copy()
    stock = {}
    for category, subcategories in CATEGORY_SUBCATEGORIES.items():
        raw = data.get(category, {})
        if isinstance(raw, list):
            raw = {'default': raw}
        stock[category] = {}
        for sub in subcategories:
            stock[category][sub] = raw.get(sub, []) if isinstance(raw, dict) else []
    stock['auth'] = data.get('auth', []) if isinstance(data.get('auth', []), list) else []
    stock['required_status'] = data.get('required_status')
    stock['prefixes'] = data.get('prefixes', {}) if isinstance(data.get('prefixes', {}), dict) else {}
    stock['reaction_roles'] = data.get('reaction_roles', {}) if isinstance(data.get('reaction_roles', {}), dict) else {}
    return stock


def load_stock():
    try:
        with open(STOCK_FILE, 'r') as f:
            data = json.load(f)
            return ensure_stock_structure(data)
    except FileNotFoundError:
        return ensure_stock_structure(DEFAULT_STOCK_TEMPLATE)


def save_stock(stock):
    with open(STOCK_FILE, 'w') as f:
        json.dump(stock, f)

stock = load_stock()


def has_role(member, role_name):
    return any(role.name == role_name for role in member.roles)


def get_custom_status(member):
    for activity in member.activities:
        if isinstance(activity, discord.CustomActivity):
            return activity.name
    return None


def is_authorized():
    async def predicate(ctx):
        return ctx.author.id in stock.get('auth', []) or await bot.is_owner(ctx.author)
    return commands.check(predicate)


def get_reaction_role_name(message_id, emoji):
    return stock.get('reaction_roles', {}).get(str(message_id), {}).get(str(emoji))


async def handle_reaction_role(payload, give=True):
    if payload.guild_id is None or payload.user_id == bot.user.id:
        return

    emoji_key = str(payload.emoji)
    role_name = get_reaction_role_name(payload.message_id, emoji_key)
    if not role_name:
        return

    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return

    try:
        member = guild.get_member(payload.user_id) or await guild.fetch_member(payload.user_id)
    except discord.NotFound:
        return

    if member is None or member.bot:
        return

    role = discord.utils.get(guild.roles, name=role_name)
    if not role:
        return

    if give:
        await member.add_roles(role, reason='Reaction role assignment')
    else:
        await member.remove_roles(role, reason='Reaction role removal')


@bot.event
async def on_raw_reaction_add(payload):
    await handle_reaction_role(payload, give=True)


@bot.event
async def on_raw_reaction_remove(payload):
    await handle_reaction_role(payload, give=False)


class HelpSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label='Generate', description='Generate accounts by category/subcategory', value='generate'),
            discord.SelectOption(label='Restock', description='Add stock for a category/subcategory', value='restock'),
            discord.SelectOption(label='Authorize', description='Authorize a user to restock', value='authorize'),
            discord.SelectOption(label='SetStatus', description='Set required custom status phrase', value='setstatus'),
            discord.SelectOption(label='CheckStatus', description='Verify your custom status for the Free role', value='cstatus'),
            discord.SelectOption(label='Stock', description='Show current stock counts', value='stock'),
            discord.SelectOption(label='Prefix', description='Set or reset the server command prefix', value='prefix'),
            discord.SelectOption(label='ReactionRole', description='Configure reaction-based role assignment', value='reactionrole'),
            discord.SelectOption(label='Dashboard', description='View premium bot purchase information', value='dashboard'),
        ]
        super().__init__(placeholder='Select a command to view details', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        command_help = {
            'generate': (
                '**Usage:** `!generate <category> [subcategory]`\n'
                '**Categories:** premium, normal, booster\n'
                '**Free subcategories:** crunchyroll, mcnfa\n'
                '**Booster subcategories:** nfa, xgpu\n'
                '**Premium subcategories:** nitro_promo, nfa, xgpu, crunchyroll'
            ),
            'restock': (
                '**Usage:** `!restock <category> [subcategory]`\n'
                'Requires owner or authorized user. Same subcategories as generate.'
            ),
            'authorize': (
                '**Usage:** `!authorize @member`\n'
                'Grants a member permission to use `!restock`.'
            ),
            'setstatus': (
                '**Usage:** `!setstatus <phrase>`\n'
                'Sets the required custom status phrase for `!cstatus`.'
            ),
            'cstatus': (
                '**Usage:** `!cstatus`\n'
                'Checks your custom status and awards the Free role if it matches.'
            ),
            'stock': (
                '**Usage:** `!stock [category] [subcategory]`\n'
                'Shows the current account stock counts. Optional category/subcategory filters are supported.'
            ),
            'prefix': (
                '**Usage:** `!prefix set <prefix>` / `!prefix reset`\n'
                'Set or reset the server-specific command prefix.'
            ),
            'reactionrole': (
                '**Usage:** `!reactionrole add <emoji> <role name>`\n'
                'Create and manage reaction-based role assignment messages.'
            ),
            'dashboard': (
                '**Usage:** `!dashboard`\n'
                'View premium bot edition features and purchase information.'
            ),
        }
        selected = self.values[0]
        embed = discord.Embed(
            title=f'Help: {selected.capitalize()}',
            description=command_help.get(selected, 'No help available.'),
            color=discord.Color.blurple()
        )
        await interaction.response.edit_message(embed=embed, view=self.view)

class HelpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(HelpSelect())

@bot.command(name='help')
async def help_command(ctx):
    embed = discord.Embed(
        title='Bot Help',
        description=(
            'Use the dropdown below to find detailed command information quickly.\n\n'
            '**Commands:**\n'
            '`!generate <category> [subcategory]`\n'
            '`!restock <category> [subcategory]`\n'
            '`!authorize @member`\n'
            '`!setstatus <phrase>`\n'
            '`!cstatus`\n'
            '`!stock [category] [subcategory]`\n'
            '`!prefix set <prefix>` / `!prefix reset`\n'
            '`!reactionrole add <emoji> <role name>`\n'
            '`!dashboard`\n'
        ),
        color=discord.Color.blue(),
    )
    embed.add_field(name='Free Subcategories', value='crunchyroll, mcnfa', inline=False)
    embed.add_field(name='Booster Subcategories', value='nfa, xgpu', inline=False)
    embed.add_field(name='Premium Subcategories', value='nitro_promo, nfa, xgpu, crunchyroll', inline=False)
    await ctx.send(embed=embed, view=HelpView())

class RestockCategorySelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=category.capitalize(), value=category, description=f"Restock {category} stock")
            for category in CATEGORY_SUBCATEGORIES
        ]
        super().__init__(placeholder='Select a category to restock', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.view.author_id:
            await interaction.response.send_message('This menu is not for you.', ephemeral=True)
            return
        self.view.selected_category = self.values[0]
        self.view.stop()
        await interaction.response.edit_message(content=f'Category selected: `{self.view.selected_category}`. Next choose a subcategory below.', view=self.view)


class RestockSubcategorySelect(discord.ui.Select):
    def __init__(self, category):
        options = [
            discord.SelectOption(label=sub.capitalize(), value=sub, description=f'Restock {category} {sub}')
            for sub in CATEGORY_SUBCATEGORIES.get(category, [])
        ]
        super().__init__(placeholder='Select a subcategory to restock', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.view.author_id:
            await interaction.response.send_message('This menu is not for you.', ephemeral=True)
            return
        self.view.selected_subcategory = self.values[0]
        self.view.stop()
        await interaction.response.edit_message(content=f'Subcategory selected: `{self.view.selected_subcategory}`. Now send one account line or upload combo.txt.', view=self.view)


class RestockSelectView(discord.ui.View):
    def __init__(self, author_id, category=None):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.selected_category = category
        self.selected_subcategory = None
        if category is None:
            self.add_item(RestockCategorySelect())
        else:
            self.add_item(RestockSubcategorySelect(category))

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True


async def prompt_restock_selection(user, category=None):
    if category is None:
        view = RestockSelectView(user.id)
        message = await user.send(
            embed=discord.Embed(
                title='Restock Setup',
                description='Select the category you want to restock.',
                color=discord.Color.blurple()
            ),
            view=view
        )
        await view.wait()
        if not view.selected_category:
            try:
                await message.edit(content='Restock canceled due to timeout or no selection.', view=view)
            except Exception:
                pass
            return None, None
        category = view.selected_category

    view = RestockSelectView(user.id, category=category)
    message = await user.send(
        embed=discord.Embed(
            title='Restock Setup',
            description=f'Select the subcategory for `{category}`.',
            color=discord.Color.blurple()
        ),
        view=view
    )
    await view.wait()
    if not view.selected_subcategory:
        try:
            await message.edit(content='Restock canceled due to timeout or no selection.', view=view)
        except Exception:
            pass
        return None, None

    return category, view.selected_subcategory


async def collect_restock_items(user, category, subcategory):
    await user.send(
        f'Please send a single line account or upload a file named `combo.txt` containing one account per line.\n'
        f'The stock will be added to `{category} {subcategory}`.'
    )

    def check(message):
        return (
            message.author.id == user.id
            and isinstance(message.channel, discord.DMChannel)
            and (message.content.strip() or message.attachments)
        )

    try:
        message = await bot.wait_for('message', timeout=300.0, check=check)
    except asyncio.TimeoutError:
        await user.send('⏱️ Restock timed out. Please run `!restock` again when ready.')
        return []

    lines = []
    if message.attachments:
        attachment = message.attachments[0]
        if attachment.filename.lower() == 'combo.txt' or attachment.filename.lower().endswith('.txt'):
            data = await attachment.read()
            try:
                text = data.decode('utf-8', errors='ignore')
            except Exception:
                text = data.decode('latin-1', errors='ignore')
            for line in text.splitlines():
                line = line.strip()
                if line:
                    lines.append(line)
        else:
            await user.send('⚠️ Please upload a file named `combo.txt` or a `.txt` file with account lines.')
            return []
    else:
        content = message.content.strip()
        if content:
            for line in content.splitlines():
                line = line.strip()
                if line:
                    lines.append(line)

    return lines


@bot.command()
async def generate(ctx, category: str, subcategory: str = None):
    category = normalize_category(category)
    if not category:
        await ctx.send("❌ Invalid category. Choose from: premium, normal, booster.")
        return

    subcategory = normalize_subcategory(category, subcategory)
    if subcategory is None:
        valid_subs = ', '.join([sub for sub in CATEGORY_SUBCATEGORIES[category] if sub != 'default'])
        await ctx.send(f"❌ Invalid subcategory for `{category}`. Valid options: {valid_subs}.")
        return

    if category == 'premium' and not (await bot.is_owner(ctx.author) or has_role(ctx.author, PREMIUM_ROLE_NAME)):
        await ctx.send(f"⛔ You need the `{PREMIUM_ROLE_NAME}` role to generate premium accounts.")
        return
    if category == 'booster' and not (await bot.is_owner(ctx.author) or has_role(ctx.author, BOOSTER_ROLE_NAME)):
        await ctx.send(f"⛔ You need the `{BOOSTER_ROLE_NAME}` role to generate booster accounts.")
        return
    if category == 'normal' and not (await bot.is_owner(ctx.author) or has_role(ctx.author, FREE_ROLE_NAME)):
        await ctx.send(f"⛔ You need the `{FREE_ROLE_NAME}` role to generate free accounts. Use `!cstatus` to check your status.")
        return

    stock_list = stock[category][subcategory]
    if not stock_list:
        restock_stock(category, subcategory)
        stock_list = stock[category][subcategory]

    if not stock_list:
        await ctx.send("⚠️ Still no stock available.")
        return

    account = stock_list.pop(0)
    save_stock(stock)
    label = f"{category} {subcategory}" if subcategory != 'default' else category

    embed = discord.Embed(
        title='Account Generated',
        description=f'Here is your account for **{label}**.',
        color=discord.Color.blue()
    )
    embed.add_field(name='Account', value=f'```{account}```', inline=False)
    embed.set_footer(text='Account generation successful!')

    dm_failed = False
    try:
        await ctx.author.send(embed=embed)
    except discord.Forbidden:
        dm_failed = True

    if dm_failed:
        await ctx.send("⚠️ I couldn't send you a DM. Please allow direct messages from server members.")
    else:
        await ctx.send(embed=discord.Embed(
            description='✅ Check your DMs. Account generation successful.',
            color=discord.Color.green()
        ))

def restock_stock(category, subcategory='default'):
    if category not in CATEGORY_SUBCATEGORIES or subcategory not in CATEGORY_SUBCATEGORIES[category]:
        return
    target = stock[category][subcategory]
    for i in range(10):
        target.append(f"{category}_{subcategory}_account_{len(target) + i + 1}")
    save_stock(stock)

@bot.command()
@is_authorized()
async def restock(ctx, category: str = None, subcategory: str = None):
    if category:
        category = normalize_category(category)
        if not category:
            await ctx.send("❌ Invalid category. Choose from: premium, normal, booster.")
            return
        subcategory = normalize_subcategory(category, subcategory)
        if subcategory is None:
            valid_subs = ', '.join([sub for sub in CATEGORY_SUBCATEGORIES[category] if sub != 'default'])
            await ctx.send(f"❌ Invalid subcategory for `{category}`. Valid options: {valid_subs}.")
            return

    try:
        await ctx.author.send(embed=discord.Embed(
            title='Restock Wizard',
            description='Continue restocking in this DM. Choose the options below.',
            color=discord.Color.blurple()
        ))
    except discord.Forbidden:
        await ctx.send('⚠️ I cannot DM you. Please enable direct messages and try again.')
        return

    await ctx.send('📩 I have sent you a DM to continue restocking.')

    selected_category = category
    selected_subcategory = subcategory
    if not selected_category or not selected_subcategory:
        selected_category, selected_subcategory = await prompt_restock_selection(ctx.author, category=selected_category)
        if not selected_category or not selected_subcategory:
            return

    items = await collect_restock_items(ctx.author, selected_category, selected_subcategory)
    if not items:
        return

    target = stock[selected_category][selected_subcategory]
    target.extend(items)
    save_stock(stock)

    embed = discord.Embed(
        title='Restock Complete',
        description=f'Added {len(items)} item(s) to `{selected_category} {selected_subcategory}` stock.',
        color=discord.Color.green()
    )
    embed.add_field(name='Items Added', value='\n'.join(items[:10]) + ('\n...' if len(items) > 10 else ''), inline=False)
    await ctx.author.send(embed=embed)

@bot.command()
@commands.is_owner()
async def authorize(ctx, member: discord.Member):
    if member.id in stock['auth']:
        await ctx.send(f"ℹ️ {member.mention} is already authorized to restock.")
        return
    stock['auth'].append(member.id)
    save_stock(stock)
    await ctx.send(f"✅ {member.mention} has been authorized to restock.")

@bot.command(name='setstatus')
@commands.is_owner()
async def set_status(ctx, *, phrase: str):
    stock['required_status'] = phrase
    save_stock(stock)
    await ctx.send(f"✅ Required custom status has been set to: `{phrase}`")

@bot.command(name='cstatus')
async def check_status(ctx):
    if not ctx.guild:
        await ctx.send("⚠️ This command must be used in a server.")
        return
    required = stock.get('required_status')
    if not required:
        await ctx.send("⚠️ The owner has not set the required custom status yet.")
        return

    # Use the gateway-cached guild member so presence/activities are available.
    member = ctx.guild.get_member(ctx.author.id) or ctx.author

    # Debug: Log what activities are detected
    print(f"DEBUG: Member activities count: {len(member.activities)}")
    print(f"DEBUG: Member activities: {member.activities}")
    print(f"DEBUG: Member status: {member.status}")
    print(f"DEBUG: Bot presences intent: {bot.intents.presences}")

    for activity in member.activities:
        print(f"DEBUG: Activity type: {type(activity).__name__}, Content: {activity}")
        if isinstance(activity, discord.CustomActivity):
            print(f"DEBUG: Found CustomActivity with name: {activity.name}")

    current_status = get_custom_status(member)
    print(f"DEBUG: Final current_status result: {current_status}")

    if current_status == required:
        role = discord.utils.get(ctx.guild.roles, name=FREE_ROLE_NAME)
        if role is None:
            await ctx.send(f"⚠️ Free role `{FREE_ROLE_NAME}` was not found on this server.")
            return
        if role not in ctx.author.roles:
            await ctx.author.add_roles(role, reason="Custom status matched required phrase")
            await ctx.send(f"✅ Status matches! {ctx.author.mention} has been given the `{role.name}` role.")
        else:
            await ctx.send(f"✅ Status matches! You already have the `{role.name}` role.")
    else:
        await ctx.send(
            f"❌ Status mismatch. Required: `{required}`\nYour status: `{current_status or 'None'}`\n"
            "If you are offline or presence data is unavailable, your custom status cannot be verified."
        )


@bot.command(name='stock')
async def stock_command(ctx, category: str = None, subcategory: str = None):
    if category:
        category = normalize_category(category)
        if not category:
            await ctx.send("❌ Invalid category. Choose from: premium, normal, booster.")
            return
        if subcategory:
            subcategory = normalize_subcategory(category, subcategory)
            if subcategory is None:
                valid_subs = ', '.join([sub for sub in CATEGORY_SUBCATEGORIES[category] if sub != 'default'])
                await ctx.send(f"❌ Invalid subcategory for `{category}`. Valid options: {valid_subs}.")
                return
    elif subcategory:
        await ctx.send("❌ Please specify a category when filtering by subcategory.")
        return  
    
    embed = discord.Embed(
        title='Current Stock',
        color=discord.Color.green(),
    )
    for category, subcategories in stock.items():
        if category in ['auth', 'required_status', 'prefixes', 'reaction_roles']:
            continue
        lines = []
        for sub, items in subcategories.items():
            if sub == 'default':
                lines.append(f"Default: {len(items)}")
            else:
                lines.append(f"{sub}: {len(items)}")
        embed.add_field(name=category.capitalize(), value='\n'.join(lines), inline=False)
    await ctx.send(embed=embed)

@bot.command()
async def prefix(ctx, action: str = None, new_prefix: str = None):
    if ctx.guild is None:
        await ctx.send('❌ Prefix customization is only available in servers.')
        return

    if action is None:
        current = stock.get('prefixes', {}).get(str(ctx.guild.id), DEFAULT_PREFIX)
        await ctx.send(f'📌 Current server prefix is `{current}`. Use `!prefix set <prefix>` to change it or `!prefix reset` to restore default.')
        return

    action = action.lower()
    if action == 'set':
        if not ctx.author.guild_permissions.manage_guild and not await bot.is_owner(ctx.author):
            await ctx.send('⛔ You need Manage Server permission to change the prefix.')
            return
        if not new_prefix:
            await ctx.send('❌ Usage: `!prefix set <prefix>`')
            return
        stock.setdefault('prefixes', {})[str(ctx.guild.id)] = new_prefix
        save_stock(stock)
        await ctx.send(f'✅ Server prefix set to `{new_prefix}`.')
        return

    if action == 'reset':
        if not ctx.author.guild_permissions.manage_guild and not await bot.is_owner(ctx.author):
            await ctx.send('⛔ You need Manage Server permission to reset the prefix.')
            return
        stock.get('prefixes', {}).pop(str(ctx.guild.id), None)
        save_stock(stock)
        await ctx.send(f'✅ Prefix reset to default `{DEFAULT_PREFIX}`.')
        return

    await ctx.send('❌ Usage: `!prefix set <prefix>` or `!prefix reset`.')

@bot.command(name='reactionrole')
@commands.has_guild_permissions(manage_roles=True)
async def reactionrole(ctx, subcommand: str = None, emoji: str = None, *, role_name: str = None):
    if ctx.guild is None:
        await ctx.send('❌ Reaction roles are only configurable in servers.')
        return

    if subcommand is None:
        await ctx.send('❌ Usage: `!reactionrole add <emoji> <role name>` or `!reactionrole list` or `!reactionrole remove <emoji>`.')
        return

    subcommand = subcommand.lower()
    if subcommand == 'add':
        if not emoji or not role_name:
            await ctx.send('❌ Usage: `!reactionrole add <emoji> <role name>`')
            return
        role = discord.utils.get(ctx.guild.roles, name=role_name)
        if role is None:
            await ctx.send(f'⚠️ Role `{role_name}` not found.')
            return
        message = await ctx.send(f'React with {emoji} to get the `{role.name}` role.')
        await message.add_reaction(emoji)
        stock.setdefault('reaction_roles', {}).setdefault(str(message.id), {})[str(emoji)] = role.name
        save_stock(stock)
        await ctx.send(f'✅ Reaction role created for {emoji} → `{role.name}`.')
        return

    if subcommand == 'list':
        entries = []
        for message_id, mapping in stock.get('reaction_roles', {}).items():
            for emoji_key, role_name in mapping.items():
                entries.append(f'Message {message_id}: {emoji_key} → {role_name}')
        if not entries:
            await ctx.send('ℹ️ No reaction roles configured yet.')
            return
        await ctx.send('📋 Reaction role mappings:\n' + '\n'.join(entries))
        return

    if subcommand == 'remove':
        if not emoji:
            await ctx.send('❌ Usage: `!reactionrole remove <emoji>`')
            return
        removed = False
        for message_id, mapping in list(stock.get('reaction_roles', {}).items()):
            if str(emoji) in mapping:
                mapping.pop(str(emoji), None)
                removed = True
                if not mapping:
                    stock['reaction_roles'].pop(message_id, None)
        if removed:
            save_stock(stock)
            await ctx.send(f'✅ Removed reaction role for {emoji}.')
        else:
            await ctx.send(f'⚠️ No reaction role found for {emoji}.')
        return

    await ctx.send('❌ Unknown reactionrole subcommand. Use add, list, or remove.')

class PremiumDashboardView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label='Purchase Premium', url=DASHBOARD_URL))

@bot.command(name='dashboard', aliases=['premium', 'store'])
async def dashboard(ctx):
    owner_text = f'<@{OWNER_ID}>' if OWNER_ID else 'the bot owner'
    embed = discord.Embed(
        title='Premium Bot Dashboard',
        description='Upgrade to the premium edition for extra features, priority support, and custom configuration options.',
        color=discord.Color.gold(),
    )
    embed.add_field(name='Premium Features', value='• Priority restock access\n• Custom subcategory support\n• Reaction role setup\n• Per-server prefix support\n• Dedicated owner support', inline=False)
    embed.add_field(name='Purchase', value=f'See the premium offer and buy here: {DASHBOARD_URL}', inline=False)
    embed.set_footer(text=f'Contact {owner_text} for licensing questions.')
    await ctx.send(embed=embed, view=PremiumDashboardView())

class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ['/', '/index.html']:
            self.send_error(404, 'Not Found')
            return
        content = f"""
<!DOCTYPE html>
<html lang='en'>
<head>
    <meta charset='UTF-8'>
    <title>Premium Bot Dashboard</title>
    <style>
        body {{ font-family: Arial, sans-serif; background: #0b0d17; color: #e6ecff; margin: 0; padding: 30px; }}
        .card {{ background: #11152b; border-radius: 14px; padding: 24px; max-width: 720px; margin: auto; box-shadow: 0 18px 40px rgba(0, 0, 0, 0.35); }}
        h1 {{ margin-top: 0; color: #79a1ff; }}
        a.button {{ display: inline-block; margin-top: 18px; padding: 14px 24px; background: #7289da; color: #fff; text-decoration: none; border-radius: 8px; }}
        ul {{ line-height: 1.8; }}
    </style>
</head>
<body>
    <div class='card'>
        <h1>Premium Bot Dashboard</h1>
        <p>Upgrade to the premium edition for extra features, priority support, and server-specific configuration.</p>
        <h2>Features</h2>
        <ul>
            <li>Priority restock access</li>
            <li>Custom subcategory support</li>
            <li>Reaction role setup</li>
            <li>Per-server prefix support</li>
            <li>Dedicated owner support</li>
        </ul>
        <a class='button' href='{DASHBOARD_URL}'>Purchase Premium</a>
        <p style='margin-top: 20px; font-size: 0.9em;'>If you are using Cloudflare Tunnel, point the tunnel at <strong>http://localhost:{DASHBOARD_PORT}</strong> and set <code>CLOUDFLARE_TUNNEL_URL</code> to the public URL.</p>
    </div>
</body>
</html>
"""
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(content.encode('utf-8'))))
        self.end_headers()
        self.wfile.write(content.encode('utf-8'))

    def log_message(self, format, *args):
        return


def start_dashboard_server():
    server = HTTPServer((DASHBOARD_HOST, DASHBOARD_PORT), DashboardHandler)
    print(f'✅ Dashboard server running at http://{DASHBOARD_HOST}:{DASHBOARD_PORT}')
    server.serve_forever()

threading.Thread(target=start_dashboard_server, daemon=True).start()

bot.run(TOKEN)

