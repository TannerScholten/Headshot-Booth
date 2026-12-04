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
    if propertyTable.exportMode ~= "hud_review" and propertyTable.exportMode ~= "digital_only" then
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
                        { title = "Send to Booth HUD (Choose Print + Framed Upload)", value = "hud_review" },
                        { title = "Digital Gallery Only (0 Prints - Framed Upload)", value = "digital_only" },
                    },
                },
            },
            viewFactory:row {
                viewFactory:static_text {
                    title = "Exports 95% sRGB JPEGs directly to 127.0.0.1:8000/api/ingest-keeper for 4x6 Plaid framing and Zenfolio sync.",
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
    if exportMode ~= "digital_only" then
        exportMode = "hud_review"
    end

    local progressTitle = exportMode == "digital_only"
        and string.format( "Sending %d digital-only framed keeper(s) to Zenfolio...", nPhotos )
        or ( nPhotos > 1
            and string.format( "Sending %d keepers to Party Print Booth...", nPhotos )
            or "Sending keeper to Party Print Booth..." )

    exportContext:configureProgress {
        title = progressTitle,
    }

    local apiUrl = "http://127.0.0.1:8000/api/ingest-keeper"
    local successCount = 0
    local failures = {}
    local lastJobNumber = nil

    for _, rendition in exportContext:renditions{ stopIfCanceled = true } do
        local success, pathOrMessage = rendition:waitForRender()
        if success then
            local filePath = pathOrMessage
            local filename = LrPathUtils.leafName( filePath )

            local rating = 0
            if rendition.photo then
                local ok, rawRating = pcall( function()
                    return rendition.photo:getRawMetadata( "rating" )
                end )
                if ok and type( rawRating ) == "number" then
                    rating = math.max( 0, math.min( 5, math.floor( rawRating ) ) )
                end
            end

            local mimeChunks = {
                {
                    name = "export_mode",
                    value = exportMode,
                },
                {
                    name = "rating",
                    value = tostring( rating ),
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
        if exportMode == "digital_only" then
            LrDialogs.showBezel( string.format( "Queued %d Digital-Only Keeper(s) for Zenfolio", successCount ), 3 )
        elseif nPhotos == 1 and lastJobNumber then
            LrDialogs.showBezel( string.format( "Sent Job #%04d to Print Booth", lastJobNumber ), 3 )
        else
            LrDialogs.showBezel( string.format( "Sent %d Keeper(s) to Print Booth", successCount ), 3 )
        end
    elseif successCount > 0 then
        LrDialogs.showBezel( string.format( "Sent %d, %d failed - check Booth HUD", successCount, #failures ), 4 )
    else
        LrDialogs.showBezel( "Booth server offline? Start run_booth.bat (127.0.0.1:8000)", 4 )
    end
end

return exportServiceProvider
