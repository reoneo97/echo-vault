import { App, PluginSettingTab, Setting } from "obsidian";
import type EchoVaultPlugin from "../main";

export class EchoVaultSettingTab extends PluginSettingTab {
    plugin: EchoVaultPlugin;

    constructor(app: App, plugin: EchoVaultPlugin) {
        super(app, plugin);
        this.plugin = plugin;
    }

    display(): void {
        const { containerEl } = this;
        containerEl.empty();

        new Setting(containerEl)
            .setName("Backend URL")
            .setDesc("EchoVault server backend. Card generation and the tutor run there; this machine never calls an LLM.")
            .addText((text) =>
                text
                    .setPlaceholder("https://echovault.reoneo.dev/backend")
                    .setValue(this.plugin.settings.backendUrl)
                    .onChange(async (value) => {
                        this.plugin.settings.backendUrl = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Flashcard folder")
            .setDesc("Folder in your vault where flashcard data is stored")
            .addText((text) =>
                text
                    .setPlaceholder("EchoVault")
                    .setValue(this.plugin.settings.flashcardFolderPath)
                    .onChange(async (value) => {
                        this.plugin.settings.flashcardFolderPath = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Data file name")
            .setDesc("Name of the JSON file storing flashcards")
            .addText((text) =>
                text
                    .setPlaceholder("flashcards.json")
                    .setValue(this.plugin.settings.dataFileName)
                    .onChange(async (value) => {
                        this.plugin.settings.dataFileName = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Max cards per generation")
            .setDesc("Maximum number of flashcards to generate per commit")
            .addSlider((slider) =>
                slider
                    .setLimits(1, 30, 1)
                    .setValue(this.plugin.settings.maxCardsPerGeneration)
                    .setDynamicTooltip()
                    .onChange(async (value) => {
                        this.plugin.settings.maxCardsPerGeneration = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Scoped folders")
            .setDesc(
                "Only generate cards from notes inside these folders (comma-separated, e.g. \"knowledge,courses\"). " +
                "Leave empty to process the entire vault."
            )
            .addText((text) =>
                text
                    .setPlaceholder("knowledge,courses")
                    .setValue(this.plugin.settings.scopedFolders)
                    .onChange(async (value) => {
                        this.plugin.settings.scopedFolders = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Exclude file prefixes")
            .setDesc(
                "Skip files whose name starts with these prefixes (comma-separated). " +
                "Default \"_\" skips auto-generated index files like _index.md. " +
                "Clear this field to process all files."
            )
            .addText((text) =>
                text
                    .setPlaceholder("_")
                    .setValue(this.plugin.settings.excludeFilePrefixes)
                    .onChange(async (value) => {
                        this.plugin.settings.excludeFilePrefixes = value;
                        await this.plugin.saveSettings();
                    })
            );

        new Setting(containerEl)
            .setName("Device name")
            .setDesc(
                "Names this computer's review log (reviews/<name>.jsonl). Use a different name on " +
                "every device that reviews cards — never reuse \"phone\" (mobile review app) or \"mcp\" (MCP server). " +
                "Lowercase letters, digits and dashes."
            )
            .addText((text) =>
                text
                    .setPlaceholder("mac")
                    .setValue(this.plugin.settings.deviceName)
                    .onChange(async (value) => {
                        const name = value.trim().toLowerCase();
                        if (!/^[a-z0-9-]+$/.test(name) || name === "phone" || name === "mcp") return;
                        this.plugin.settings.deviceName = name;
                        await this.plugin.saveSettings();
                        await this.plugin.reloadReviews();
                    })
            );
    }
}
