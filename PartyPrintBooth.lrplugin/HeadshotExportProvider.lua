--[[----------------------------------------------------------------------------
HeadshotExportProvider.lua
Lightroom Classic Export Service Provider for Party Print Booth
------------------------------------------------------------------------------]]

local LrPathUtils = import 'LrPathUtils'
local LrFileUtils = import 'LrFileUtils'
local LrDialogs   = import 'LrDialogs'
local LrHttp      = import 'LrHttp'
local LrView      = import 'LrView'

local exportServiceProvider = {}

exportServiceProvider.hideSections = { 'exportLocation' }
exportServiceProvider.canExportToTemporaryLocation = true
exportServiceProvider.allowFileFormats = { 'JPEG' }
exportServiceProvider.allowColorSpaces = { 'sRGB' }
exportServiceProvider.canExportVideo = false

exportServiceProvider.exportPresetFields = {
    { key = 'deliveryService', default = 'PartyPrintBooth' },
    { key = 'exportMode', default = 'hud_review' },
}

function exportServiceProvider.startDialog( propertyTable )
    propertyTable.LR_cantExportBecause = nil
    propertyTable.LR_format = "JPEG"
    propertyTable.LR_jpeg_quality = 0.95
    propertyTable.LR_export_colorSpace = "sRGB"
    propertyTable.LR_metadata_filter = "all"
    propertyTable.LR_embeddedMetadataOption = "all"
    propertyTable.LR_outputSharpeningOn = false
    propertyTable.LR_size_doConstrain = false
    if not propertyTable.exportMode then
        propertyTable.exportMode = "hud_review"
    end
end

function exportServiceProvider.sectionsForTopOfDialog( f, propertyTable )
    local viewFactory = f or LrView.osFactory()
    local bind = LrView.bind
    return {
        {
            title = "Party Print Booth",
            synopsis = bind { key = 'exportMode', object = propertyTable },
            viewFactory:row {
                spacing = viewFactory:control_spacing(),
                viewFactory:static_text {
                    title = "Workflow Mode:",
                    width = LrView.share 'ppb_label_width',
                    alignment = 'right',
                },
                viewFactory:popup_menu {
                    value = bind 'exportMode',
                    width_in_chars = 46,
                    items = {
                        { title = "Send to Booth HUD (Choose Print + Upload)", value = "hud_review" },
                        { title = "Digital Gallery Only (0 Prints — Auto-Upload)", value = "digital_only" },
                        { title = "Roaming / Candid - Clean Gallery Upload (0 Prints, Unframed)", value = "roaming_clean" },
                    },
                },
            },
            viewFactory:row {
                viewFactory:static_text {
                    title = "Exports 95% sRGB JPEGs directly to localhost:8000/api/ingest-keeper for 4x6 framing (or clean roaming upload) and Zenfolio sync.",
                    fill_horizontal = 1,
                    height_in_lines = 2,
                },
            },
        },
    }
end

function exportServiceProvider.processRenderedPhotos( functionContext, exportContext )
    local exportSession = exportContext.exportSession
    local nPhotos = exportSession:countRenditions()
    local exportMode = (exportContext.propertyTable and exportContext.propertyTable.exportMode) or "hud_review"

    local progressTitle
    if exportMode == "roaming_clean" then
        progressTitle = string.format( "Uploading %d roaming candid(s) to Zenfolio...", nPhotos )
    elseif exportMode == "digital_only" then
        progressTitle = string.format( "Sending %d digital-only keeper(s) to Zenfolio...", nPhotos )
    else
        progressTitle = nPhotos > 1
            and string.format( "Sending %d keepers to Party Print Booth...", nPhotos )
            or "Sending keeper to Party Print Booth..."
    end

    exportContext:configureProgress {
        title = progressTitle,
    }

    local apiUrl = "http://localhost:8000/api/ingest-keeper"
    local successCount = 0
    local failures = {}
    local lastJobNumber = nil

    for _, rendition in exportContext:renditions{ stopIfCanceled = true } do
        local success, pathOrMessage = rendition:waitForRender()
        if success then
            local filePath = pathOrMessage
            local filename = LrPathUtils.leafName( filePath )

            local mimeChunks = {
                {
                    name = "export_mode",
                    value = exportMode,
                },
                {
                    name = "file",
                    fileName = filename,
                    filePath = filePath,
                    contentType = "image/jpeg",
                },
            }

            -- LrHttp.postMultipart(url, mimeChunks, headers, timeout, callback)
            local responseBody, responseHeaders = LrHttp.postMultipart( apiUrl, mimeChunks, nil, 10 )

            -- Remove Lightroom's temporary rendered file immediately after upload attempt
            pcall( LrFileUtils.delete, filePath )

            if responseHeaders and responseHeaders.status == 200 then
                successCount = successCount + 1
                if responseBody then
                    local jobNum = responseBody:match('"job_number"%s*:%s*(%d+)')
                    if jobNum then
                        lastJobNumber = tonumber(jobNum)
                    end
                end
            else
                local statusText = responseHeaders and tostring(responseHeaders.status) or "unreachable"
                table.insert( failures, string.format( "%s (%s)", filename, statusText ) )
            end
        else
            table.insert( failures, string.format( "Render failed: %s", tostring( pathOrMessage ) ) )
        end
    end

    if #failures == 0 and successCount > 0 then
        if exportMode == "roaming_clean" then
            LrDialogs.showBezel( string.format( "Queued %d Roaming Candid(s) for Zenfolio", successCount ), 3 )
        elseif exportMode == "digital_only" then
            LrDialogs.showBezel( string.format( "Queued %d Digital-Only Keeper(s) for Zenfolio", successCount ), 3 )
        elseif nPhotos == 1 and lastJobNumber then
            LrDialogs.showBezel( string.format( "Sent Job #%04d to Print Booth", lastJobNumber ), 3 )
        else
            LrDialogs.showBezel( string.format( "Sent %d Keeper(s) to Print Booth", successCount ), 3 )
        end
    elseif successCount > 0 then
        LrDialogs.showBezel( string.format( "Sent %d, %d failed - check Booth HUD", successCount, #failures ), 4 )
    else
        LrDialogs.showBezel( "Booth server offline? Start run_booth.bat (localhost:8000)", 4 )
    end
end

return exportServiceProvider
