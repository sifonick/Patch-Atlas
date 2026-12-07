param(
  [Parameter(Mandatory=$true)][ValidateSet('Read','Write')][string]$Mode,
  [Parameter(Mandatory=$true)][string]$Book,
  [string]$SourceCsv,
  [string]$QueueCsv,
  [string]$FailuresCsv,
  [switch]$GeneratedBook
)
$ErrorActionPreference = 'Stop'
function Set-ReportSheet($wb, [string]$name, [string]$path, [string[]]$columns) {
  $rows = @(Import-Csv -LiteralPath $path -Encoding UTF8)
  $sheet = $null
  foreach ($s in $wb.Worksheets) { if ($s.Name -eq $name) { $sheet = $s; break } }
  if ($sheet -and ([string]$sheet.Cells.Item(1,1).Value2 -ne $columns[0] -or
      [string]$sheet.Cells.Item(1,4).Value2 -ne $columns[3])) {
    throw "Cannot replace existing sheet '$name': it does not look like a Patch Atlas retake sheet."
  }
  if (!$sheet) { $sheet = $wb.Worksheets.Add(); $sheet.Name = $name }
  if ($sheet.AutoFilterMode) { $sheet.AutoFilterMode = $false }
  $sheet.UsedRange.Clear() | Out-Null
  $data = New-Object 'object[,]' ($rows.Count + 1), $columns.Count
  for ($j = 0; $j -lt $columns.Count; $j++) { $data[0,$j] = $columns[$j] }
  for ($i = 0; $i -lt $rows.Count; $i++) {
    for ($j = 0; $j -lt $columns.Count; $j++) { $data[($i+1),$j] = [string]$rows[$i].($columns[$j]) }
  }
  $rng = $sheet.Range($sheet.Cells.Item(1,1), $sheet.Cells.Item(($rows.Count + 1),$columns.Count))
  $rng.NumberFormat = '@'
  $rng.Value2 = $data
  $head = $sheet.Range($sheet.Cells.Item(1,1), $sheet.Cells.Item(1,$columns.Count))
  $head.Font.Bold = $true
  $head.Font.Color = 16777215
  $head.Interior.Color = 3682865
  if ($rows.Count -gt 0) { $rng.AutoFilter() | Out-Null }
  for ($j = 1; $j -le $columns.Count; $j++) {
    $col = $sheet.Columns.Item($j)
    $col.ColumnWidth = if ($columns[$j-1] -match 'reason|path|notes|image') { 52 } else { 22 }
  }
  if ($name -eq 'PA Retake Status') { $sheet.Activate() }
}
$excel = $null
$wb = $null
try {
  $excel = New-Object -ComObject Excel.Application
  $excel.Visible = $false
  $excel.DisplayAlerts = $false
  $excel.EnableEvents = $false
  $excel.AutomationSecurity = 3
  $excel.AskToUpdateLinks = $false
  $exists = Test-Path -LiteralPath $Book
  if ($exists) { $wb = $excel.Workbooks.Open($Book, 0, ($Mode -eq 'Read')) }
  elseif ($Mode -eq 'Write' -and $SourceCsv) { $wb = $excel.Workbooks.Add() }
  else { throw "Excel workbook not found: $Book" }
  if ($Mode -eq 'Read') {
    $source = $null
    foreach ($s in $wb.Worksheets) {
      if ($s.Name -in @('PA Retake Status','PA Repeated Failures')) { continue }
      $cols = $s.UsedRange.Columns.Count
      for ($row = 1; $row -le [Math]::Min(12, $s.UsedRange.Rows.Count); $row++) {
        $headers = @()
        for ($col = 1; $col -le $cols; $col++) { $headers += [string]$s.Cells.Item($row,$col).Value2 }
        if ('Original image path' -in $headers -and 'Needs' -in $headers) { $source = $s; break }
      }
      if ($source) { break }
    }
    if (!$source) { throw 'No sheet has the Object Finder report columns Original image path and Needs.' }
    $last = $source.UsedRange.Row + $source.UsedRange.Rows.Count - 1
    if ($last -le $row) { throw 'The report sheet has no entries.' }
    $v = $source.Range($source.Cells.Item($row+1,1),$source.Cells.Item($last,$headers.Count)).Value2
    $output = for ($i=1; $i -le ($last-$row); $i++) {
      $rec = [ordered]@{}
      for ($j=1; $j -le $headers.Count; $j++) {
        $name = $headers[$j-1].Trim()
        if ($name -and !$rec.Contains($name)) { $rec[$name] = [string]$v[$i,$j] }
      }
      [pscustomobject]$rec
    }
    $output | Export-Csv -LiteralPath $SourceCsv -Encoding UTF8 -NoTypeInformation
  } else {
    if ($wb.ReadOnly) { throw 'Close the progress workbook in Excel so the batch can save it.' }
    if ($exists -and $GeneratedBook) {
      $names = @($wb.Worksheets | ForEach-Object { $_.Name })
      if ('Photo Status' -notin $names -or 'PA Retake Status' -notin $names) {
        throw 'A different workbook already uses the generated output name. Rename it before running again.'
      }
    }
    if (!$exists) {
      $first = Import-Csv -LiteralPath $SourceCsv -Encoding UTF8 | Select-Object -First 1
      if (!$first) { throw 'The source CSV is empty.' }
      Set-ReportSheet $wb 'Photo Status' $SourceCsv @($first.PSObject.Properties.Name) | Out-Null
    }
    $columns = @('Category','Subcategory','Object','Original image path','Side','Status','Attempts','Reason','Target','Photo path','Updated UTC')
    Set-ReportSheet $wb 'PA Repeated Failures' $FailuresCsv $columns | Out-Null
    Set-ReportSheet $wb 'PA Retake Status' $QueueCsv $columns
    if ($exists) { $wb.Save() }
    else { $wb.SaveAs($Book,51) }
  }
} finally {
  if ($wb) { $wb.Close($false) }
  if ($excel) { $excel.Quit() }
}
