import os
import shutil
import subprocess
import traceback
from functools import partial
from pathlib import Path

import requests
from gi.repository import GLib, Gdk, GdkPixbuf

from common import Manager, Provider, Channel, MOVIES_GROUP, PROVIDERS_PATH, SERIES_GROUP, TV_GROUP, async_function, idle_function
from xtream import XTream

PROVIDER_OBJ, PROVIDER_NAME = range(2)
PROVIDER_TYPE_ID, PROVIDER_TYPE_NAME = range(2)

GROUP_OBJ, GROUP_NAME = range(2)
CHANNEL_OBJ, CHANNEL_NAME, CHANNEL_LOGO = range(3)

COL_PROVIDER_NAME, COL_PROVIDER = range(2)

PROVIDER_TYPE_URL = "url"
PROVIDER_TYPE_LOCAL = "local"
PROVIDER_TYPE_XTREAM = "xtream"

class AppLogic:
    def __init__(self, main_window):
        self.main_window = main_window
        self.settings = main_window.settings
        self.manager = main_window.manager
        self.ia = main_window.ia
        self.providers = []
        self.active_provider = None
        self.x = None # for xtream

    @async_function
    def reload(self, page=None, refresh=False):
        self.main_window.favorite_data = self.manager.load_favorites()
        self.main_window.status(_("Loading providers..."))
        self.providers = []
        for provider_info in self.settings.get_strv("providers"):
            try:
                provider = Provider(name=None, provider_info=provider_info)

                # Add provider to list. This must be done so that it shows up in the
                # list of providers for editing.
                self.providers.append(provider)

                if provider.type_id != "xtream":
                    # Download M3U
                    if refresh:
                        self.main_window.status(_("Downloading playlist..."), provider)
                    else:
                        self.main_window.status(_("Getting playlist..."), provider)
                    ret = self.manager.get_playlist(provider, refresh=refresh)
                    if ret:
                        self.main_window.status(_("Checking playlist..."), provider)
                        if self.manager.check_playlist(provider):
                            self.main_window.status(_("Loading channels..."), provider)
                            self.manager.load_channels(provider)
                            if provider.name == self.settings.get_string("active-provider"):
                                self.active_provider = provider
                            self.main_window.status(None)
                            print("%s: %d channels, %d groups, %d series, %d movies" % (provider.name, \
                                len(provider.channels), len(provider.groups), len(provider.series), len(provider.movies)))
                    else:
                        self.main_window.status(_("Failed to download playlist from %s") %  provider.name, provider)

                else:
                    # Load xtream class
                    from xtream import XTream

                    # Download via Xtream
                    self.x = XTream(
                        provider.name,
                        provider.username,
                        provider.password,
                        provider.url,
                        hide_adult_content=False,
                        user_agent=self.settings.get_string("user-agent"),
                        cache_path=PROVIDERS_PATH,
                    )
                    if self.x.auth_data != {{}}:
                        print("XTREAM `{}` Loading Channels".format(provider.name))
                        # Save default cursor
                        current_cursor = self.main_window.window.get_window().get_cursor()
                        # Set waiting cursor
                        self.main_window.window.get_window().set_cursor(Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "wait"))
                        # Load data
                        self.x.load_iptv()
                        # Restore default cursor
                        self.main_window.window.get_window().set_cursor(current_cursor)
                        # Inform Provider of data
                        provider.channels = self.x.channels
                        provider.movies = self.x.movies
                        provider.series = self.x.series
                        provider.groups = self.x.groups

                        # Change redownload timeout
                        self.main_window.reload_timeout_sec = 60 * 60 * 2  # 2 hours
                        if self.main_window._timerid:
                            GLib.source_remove(self.main_window._timerid)
                        self.main_window._timerid = GLib.timeout_add_seconds(self.main_window.reload_timeout_sec, self.force_reload)

                        # If no errors, approve provider
                        if provider.name == self.settings.get_string("active-provider"):
                            self.active_provider = provider
                        self.main_window.status(None)
                    else:
                        print("XTREAM Authentication Failed")

            except Exception as e:
                print(e)
                traceback.print_exc()
                print("Couldn't parse provider info: ", provider_info)

        # If there are more than 1 providers and no Active Provider, set to the first one
        if len(self.providers) > 0 and self.active_provider is None:
            self.active_provider = self.providers[0]

        self.main_window.refresh_providers_page()

        if page is not None:
            self.main_window.navigate_to(page)
        self.main_window.status(None)
        self.main_window.latest_search_bar_text = None

    def force_reload(self):
        self.reload(page=None, refresh=True)
        return False

    def save(self):
        provider_strings = []
        for provider in self.providers:
            provider_strings.append(provider.get_info())
        self.settings.set_strv("providers", provider_strings)
        self.reload(page="providers_page", refresh=True)

    def on_provider_ok_button(self, widget):
        type_id = self.main_window.provider_type_combo.get_model()[self.main_window.provider_type_combo.get_active()][PROVIDER_TYPE_ID]
        name = self.main_window.name_entry.get_text()
        if self.main_window.edit_mode:
            provider = self.main_window.marked_provider
            provider.name = name
        else:
            provider = Provider(name=name, provider_info=None)
            self.providers.append(provider)
        provider.type_id = type_id
        provider.url = self.main_window.get_url()
        provider.username = self.main_window.username_entry.get_text()
        provider.password = self.main_window.password_entry.get_text()
        provider.epg = self.main_window.epg_entry.get_text()
        self.save()

    def on_delete_yes_button(self, widget):
        self.providers.remove(self.main_window.marked_provider)
        if self.active_provider == self.main_window.marked_provider:
            self.active_provider = None
        self.main_window.marked_provider = None
        self.save()

    @async_function
    def on_clear_icon_cache_button_clicked(self, widget, provider: Provider):
        for channel in provider.channels:
            if channel.logo_path:
                Path(channel.logo_path).unlink(missing_ok=True)

    def on_edit_button_clicked(self, widget, provider):
        self.main_window.marked_provider = provider
        self.main_window.name_entry.set_text(provider.name)
        self.main_window.username_entry.set_text(provider.username)
        self.main_window.password_entry.set_text(provider.password)
        self.main_window.epg_entry.set_text(provider.epg)
        if provider.type_id == PROVIDER_TYPE_LOCAL:
            self.main_window.url_entry.set_text("")
            self.main_window.path_entry.set_text(provider.url)
        else:
            self.main_window.path_entry.set_text("")
            self.main_window.url_entry.set_text(provider.url)

        model = self.main_window.provider_type_combo.get_model()
        iter = model.get_iter_first()
        while iter:
            type_id = model.get_value(iter, PROVIDER_TYPE_ID)
            if provider.type_id == type_id:
                self.main_window.provider_type_combo.set_active_iter(iter)
                break
            iter = model.iter_next(iter)
        self.main_window.edit_mode = True
        self.main_window.navigate_to("add_page", provider.name)
        self.main_window.provider_ok_button.set_sensitive(True)
        self.main_window.name_entry.grab_focus()
        self.main_window.set_provider_type(provider.type_id)

    def on_delete_button_clicked(self, widget, provider):
        self.main_window.navigate_to("delete_page", provider.name)
        self.main_window.marked_provider = provider

    def on_new_provider_button(self, widget):
        self.main_window.name_entry.set_text("")
        self.main_window.url_entry.set_text("")
        self.main_window.set_provider_type(PROVIDER_TYPE_URL)
        model = self.main_window.provider_type_combo.get_model()
        iter = model.get_iter_first()
        while iter:
            type_id = model.get_value(iter, PROVIDER_TYPE_ID)
            if type_id == PROVIDER_TYPE_URL:
                self.main_window.provider_type_combo.set_active_iter(iter)
                break
            iter = model.iter_next(iter)
        self.main_window.navigate_to("add_page")
        self.main_window.edit_mode = False
        self.main_window.provider_ok_button.set_sensitive(False)
        self.main_window.name_entry.grab_focus()

    def on_reset_providers_button(self, widget):
        self.main_window.navigate_to("reset_page")

    def on_provider_type_combo_changed(self, widget):
        type_id = self.main_window.provider_type_combo.get_model()[self.main_window.provider_type_combo.get_active()][PROVIDER_TYPE_ID]
        self.main_window.set_provider_type(type_id)

    def get_url(self):
        type_id = self.main_window.provider_type_combo.get_model()[self.main_window.provider_type_combo.get_active()][PROVIDER_TYPE_ID]
        if type_id == PROVIDER_TYPE_LOCAL:
            widget = self.main_window.path_entry
        else:
            widget = self.main_window.url_entry

        url = widget.get_text().strip()
        if url == "":
            return ""
        if "://" not in url:
            if type_id == PROVIDER_TYPE_LOCAL:
                url = "file://%s" % url
            else:
                url = "http://%s" % url
        return url

    def on_provider_selected(self, widget, provider):
        self.active_provider = provider
        self.settings.set_string("active-provider", provider.name)
        self.main_window.init_channels_listbox()
        self.main_window.navigate_to("landing_page")

    @async_function
    def download_channel_logos(self, logos_to_refresh):
        headers = {
            "User-Agent": self.settings.get_string("user-agent"),
            "Referer": self.settings.get_string("http-referer"),
        }
        for channel, image in logos_to_refresh:
            if channel.logo_path is None:
                continue
            if os.path.isfile(channel.logo_path):
                continue
            try:
                response = requests.get(channel.logo, headers=headers, timeout=10, stream=True)
                if response.status_code == 200:
                    response.raw.decode_content = True
                    with open(channel.logo_path, "wb") as f:
                        shutil.copyfileobj(response.raw, f)
                        self.main_window.refresh_channel_logo(channel, image)
            except Exception as e:
                print(e)

    @idle_function
    def refresh_channel_logo(self, channel, image):
        image.set_from_surface(self.main_window.get_channel_surface(channel.logo_path))

    def get_channel_surface(self, path):
        try:
            if self.main_window.content_type == TV_GROUP:
                surface = self.main_window.get_surface_for_file(path, 64, 32)
            elif self.main_window.content_type == MOVIES_GROUP:
                surface = self.main_window.get_surface_for_file(path, 200, 200)
            else:
                surface = self.main_window.get_surface_for_file(path, 200, 200)
        except Exception:
            surface = self.main_window.get_surface_for_file(os.path.join(self.main_window.DATA_DIR, "generic_tv_logo.png"), 22, 22)
        return surface

    def get_surf_based_image(self, filename, width, height):
        surf = self.main_window.get_surface_for_file(filename, width, height)
        return Gtk.Image.new_from_surface(surf)

    @async_function
    def get_imdb_details(self, name):
        movies = self.ia.search_movie(name)
        match = None
        for movie in movies:
            self.ia.update(movie)
            if movie.get("plot") is not None:
                match = movie
                break
        self.main_window.refresh_info_section(match)
