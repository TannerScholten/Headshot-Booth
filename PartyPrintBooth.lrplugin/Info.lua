return {
    LrSdkVersion = 3.0,
    LrSdkMinimumVersion = 2.0,
    LrToolkitIdentifier = 'com.tannerscholten.partyprintbooth',
    LrPluginName = 'Party Print Booth',
    LrPluginInfoUrl = 'https://www.tannereli.com',

    -- Custom Export Service Provider
    LrExportServiceProvider = {
        title = "Party Print Booth",
        file = 'HeadshotExportProvider.lua',
    },

    VERSION = { major=2, minor=0, revision=0, build="20261204", },
}
