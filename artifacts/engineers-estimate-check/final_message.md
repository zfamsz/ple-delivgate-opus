

<｜DSML｜ calls>
<｜DSML｜ invoke name="bash">
<｜DSML｜ parameter name="command" string="true">cd /filesystem && python3 - <<'EOF'
import openpyxl
wb=openpyxl.load_workbook('Reports-Studies/DSR_Ph3_StormDrain_HGL.xlsx',data_only=True)
ws=wb['Pipe Schedule']
print('PIPE SCHEDULE')
for r in range(4,19):
    print([ws.cell(r,c).value for c in range(1,7)])
wb2=openpyxl.load_workbook('Cost Estimates/DSR_Ph3_Engineers_Estimate.xlsx',data_only=True)
ws2=wb2['Estimate']
print('ESTIMATE SEC2')
for r in range(18,34):
    print(r,[ws2.cell(r,c).value for c in range(1,7)])
EOF
echo ==== UCS SEC2
sed -n 74,124p "/tmp/txt/Cost Estimates__CC_Unit_Cost_Schedule.pdf.txt"</｜DSML｜ parameter>
</｜DSML｜ invoke>
</｜DSML｜ calls>