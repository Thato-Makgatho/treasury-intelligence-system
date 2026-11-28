$ErrorActionPreference = 'Stop'

$ProjectRoot = Join-Path $HOME 'Documents\TREASURY_INTELLIGENCE_SYSTEM'
$ForecastPath = Join-Path $ProjectRoot '03_DATA\processed\cash_forecast_detail.csv'
$FxPath = Join-Path $ProjectRoot '03_DATA\processed\fx_exposure_weekly.csv'
$OutputPath = Join-Path $ProjectRoot '03_DATA\processed\fx_liquidity_bridge.csv'

$Invariant = [Globalization.CultureInfo]::InvariantCulture
$NumberStyles = [Globalization.NumberStyles]::Number
$MinimumLiquidity = [decimal]2000000
$FxShock = [decimal]0.15

Write-Host "`nFX AND LIQUIDITY BRIDGE - CONTROLLED RUN" -ForegroundColor Cyan

# Confirm the source files exist before processing.
foreach ($File in @($ForecastPath, $FxPath)) {
    if (-not (Test-Path -LiteralPath $File)) {
        throw "Required input file not found: $File"
    }
}

# Use the Base forecast because it has no FX depreciation shock embedded.
$BaseForecast = @(
    Import-Csv -LiteralPath $ForecastPath |
        Where-Object { $_.Scenario -eq 'Base' } |
        Sort-Object { [datetime]::ParseExact($_.Week_Start, 'yyyy-MM-dd', $Invariant) }
)

if ($BaseForecast.Count -ne 13) {
    throw "Expected 13 Base forecast weeks, found $($BaseForecast.Count)."
}

# Read the original Python-generated FX exposure file.
# Do NOT read fx_weekly_shock_sensitivity.csv here: that earlier PowerShell export
# used the Windows decimal comma and caused a 1,000x parsing error.
$FxRows = @(Import-Csv -LiteralPath $FxPath)
$FxByWeek = @{}

foreach ($Row in $FxRows) {
    $PayablesZAR = [decimal]::Parse(
        [string]$Row.Gross_Payables_ZAR,
        $NumberStyles,
        $Invariant
    )

    $WeeklyIncrementalCost = $PayablesZAR * $FxShock

    if ($FxByWeek.ContainsKey([string]$Row.Week_Start)) {
        $FxByWeek[[string]$Row.Week_Start] += $WeeklyIncrementalCost
    }
    else {
        $FxByWeek[[string]$Row.Week_Start] = $WeeklyIncrementalCost
    }
}

# Calculate each week's incremental FX cost and carry it forward cumulatively.
$CumulativeFxCost = [decimal]0
$Results = @(
    foreach ($Week in $BaseForecast) {
        $BaseCash = [decimal]::Parse(
            [string]$Week.Closing_Cash_ZAR,
            $NumberStyles,
            $Invariant
        )

        $WeeklyFxCost = [decimal]0
        if ($FxByWeek.ContainsKey([string]$Week.Week_Start)) {
            $WeeklyFxCost = $FxByWeek[[string]$Week.Week_Start]
        }

        $CumulativeFxCost += $WeeklyFxCost
        $AdjustedCash = $BaseCash - $CumulativeFxCost
        $Shortfall = [decimal]0
        if ($AdjustedCash -lt $MinimumLiquidity) {
            $Shortfall = $MinimumLiquidity - $AdjustedCash
        }

        [pscustomobject]@{
            Week_Start = [string]$Week.Week_Start
            Base_Cash = $BaseCash
            Weekly_FX_Cost = $WeeklyFxCost
            Cumulative_FX_Cost = $CumulativeFxCost
            FX_Adjusted_Cash = $AdjustedCash
            Liquidity_Shortfall = $Shortfall
            Below_Minimum = ($AdjustedCash -lt $MinimumLiquidity)
        }
    }
)

# Export numeric fields with invariant decimal points for reliable re-import.
$ExportRows = foreach ($Row in $Results) {
    [pscustomobject]@{
        Week_Start = $Row.Week_Start
        Base_Closing_Cash_ZAR = $Row.Base_Cash.ToString('F2', $Invariant)
        Weekly_FX_Cost_ZAR = $Row.Weekly_FX_Cost.ToString('F2', $Invariant)
        Cumulative_FX_Cost_ZAR = $Row.Cumulative_FX_Cost.ToString('F2', $Invariant)
        FX_Adjusted_Cash_ZAR = $Row.FX_Adjusted_Cash.ToString('F2', $Invariant)
        Liquidity_Shortfall_ZAR = $Row.Liquidity_Shortfall.ToString('F2', $Invariant)
        Below_Minimum = [string]$Row.Below_Minimum
    }
}
$ExportRows | Export-Csv -LiteralPath $OutputPath -NoTypeInformation -Encoding utf8

$TotalFxCost = ($Results | Measure-Object -Property Weekly_FX_Cost -Sum).Sum
$LowestCash = ($Results | Measure-Object -Property FX_Adjusted_Cash -Minimum).Minimum
$BreachCount = @($Results | Where-Object { $_.Below_Minimum }).Count
$MaximumShortfall = ($Results | Measure-Object -Property Liquidity_Shortfall -Maximum).Maximum

Write-Host "`nWEEKLY FX AND LIQUIDITY BRIDGE" -ForegroundColor Yellow
$Results |
    Select-Object Week_Start,
        @{Name='Base Cash';Expression={ 'R{0:N2}' -f $_.Base_Cash }},
        @{Name='Weekly FX Cost';Expression={ 'R{0:N2}' -f $_.Weekly_FX_Cost }},
        @{Name='Cumulative FX Cost';Expression={ 'R{0:N2}' -f $_.Cumulative_FX_Cost }},
        @{Name='FX-adjusted Cash';Expression={ 'R{0:N2}' -f $_.FX_Adjusted_Cash }},
        Below_Minimum |
    Format-Table -AutoSize

Write-Host "`nINTEGRATED RISK SUMMARY" -ForegroundColor Cyan
Write-Host ('Total additional FX cost: R{0:N2}' -f $TotalFxCost)
Write-Host ('Lowest FX-adjusted cash: R{0:N2}' -f $LowestCash)
Write-Host "Weeks below R2m minimum: $BreachCount"
Write-Host ('Maximum liquidity shortfall: R{0:N2}' -f $MaximumShortfall)
Write-Host "`nREPORT SAVED: $OutputPath" -ForegroundColor Green
Write-Host "Control checks: Base forecast weeks=$($BaseForecast.Count); FX exposure rows=$($FxRows.Count); shock=15%." -ForegroundColor DarkCyan
