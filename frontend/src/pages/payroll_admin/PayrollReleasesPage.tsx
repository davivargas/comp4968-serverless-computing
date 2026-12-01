import { Calculator, CheckCircle2, CircleAlert, ExternalLink, LockKeyhole, Send, Users } from 'lucide-react'
import { useEffect, useState } from 'react'
import PageHeader from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { toast } from 'sonner'
import { payrollAdminApi } from '@/lib/payroll_admin/api'
import type { PayPeriod, PayrollEmployee } from '@/lib/payroll_admin/types'

const date = (value: string) => new Date(`${value}T12:00:00`).toLocaleDateString('en-CA', { month: 'short', day: 'numeric', year: 'numeric' })

export default function PayrollReleasesPage() {
  const [periods, setPeriods] = useState<PayPeriod[]>([])
  const [employees, setEmployees] = useState<PayrollEmployee[]>([])
  const [loading, setLoading] = useState(true)
  const [releasing, setReleasing] = useState<string | null>(null)
  const [calculation, setCalculation] = useState<{ periodId: string; employees: number; hours: number; gross: number } | null>(null)

  const load = () => Promise.all([payrollAdminApi.listPayPeriods(), payrollAdminApi.listEmployees()]).then(([p, e]) => {
    setPeriods(p)
    setEmployees(e.employees)
  }).finally(() => setLoading(false))

  useEffect(() => { load() }, [])

  const calculate = (period: PayPeriod) => {
    const hours = employees.reduce((total, employee) => total + employee.hours, 0)
    const gross = employees.reduce((total, employee) => total + employee.gross, 0)
    setCalculation({ periodId: period.payPeriodId, employees: employees.length, hours, gross })
  }

  const release = async (period: PayPeriod) => {
    setReleasing(period.payPeriodId)
    try {
      const result = await payrollAdminApi.releasePayroll(period.payPeriodId)
      toast.success(`Payroll released for ${date(period.start)} – ${date(period.end)} (${result.paystubsCreated} pay stubs)`)
      await load()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Payroll could not be released')
    } finally { setReleasing(null) }
  }

  const openPeriod = periods.find((period) => period.status === 'OPEN')
  return <div className="mx-auto max-w-[1200px]">
    <PageHeader title="Payroll Releases" description="Calculate, review approvals, and release completed bi-weekly pay periods." />
    {openPeriod && <Card className="mb-5"><CardContent className="flex flex-wrap items-center justify-between gap-4 pt-6"><div>
      <p className="text-sm text-muted-foreground">Calculation preview · {date(openPeriod.start)} – {date(openPeriod.end)}</p>
      <p className="mt-1 text-lg font-semibold">{calculation?.periodId === openPeriod.payPeriodId ? `${calculation.employees} employees · ${calculation.hours.toLocaleString()} hours · $${calculation.gross.toLocaleString('en-CA', { minimumFractionDigits: 2 })} gross` : 'Calculate aggregated payroll totals for this period before release.'}</p>
      <p className="mt-1 text-xs text-muted-foreground">Totals come from the backend employee aggregation returned for the selected period.</p>
    </div><Button variant="outline" onClick={() => calculate(openPeriod)}><Calculator /> Calculate payroll</Button></CardContent></Card>}
    <Card><Table><TableHeader><TableRow><TableHead>Pay period</TableHead><TableHead>Pay date</TableHead><TableHead>Employees</TableHead><TableHead>Approvals</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Action</TableHead></TableRow></TableHeader><TableBody>{periods.map((period) => <TableRow key={period.payPeriodId}>
      <TableCell><p className="font-medium">{date(period.start)} – {date(period.end)}</p><p className="text-xs text-muted-foreground">{period.payPeriodId}</p></TableCell><TableCell>{date(period.payDate)}</TableCell><TableCell>{period.employeeCount}</TableCell>
      <TableCell>{period.employeeCount === 0 ? <span className="flex items-center gap-1 text-muted-foreground"><Users className="size-4" /> No employees</span> : period.unapprovedCount === 0 ? <span className="flex items-center gap-1 text-emerald-600"><CheckCircle2 className="size-4" /> All approved</span> : <span className="flex items-center gap-1 text-amber-600"><CircleAlert className="size-4" /> {period.unapprovedCount} pending</span>}</TableCell>
      <TableCell>{period.status === 'RELEASED' ? <Badge className="bg-emerald-100 text-emerald-700 hover:bg-emerald-100" variant="secondary">Released</Badge> : <Badge variant="outline">Open</Badge>}</TableCell>
      <TableCell className="text-right">{period.status === 'RELEASED' ? <span className="text-xs text-muted-foreground">{period.releasedAt ? `Released ${date(period.releasedAt.slice(0, 10))}` : 'Complete'}</span> : <Button size="sm" disabled={!period.canRelease || releasing === period.payPeriodId} onClick={() => release(period)}>{period.canRelease ? <><Send /> {releasing === period.payPeriodId ? 'Releasing...' : 'Release payroll'}</> : <><LockKeyhole /> Not ready</>}</Button>}</TableCell>
    </TableRow>)}</TableBody></Table>{loading && <CardContent className="p-8 text-center text-sm text-muted-foreground">Loading pay periods...</CardContent>}{!loading && !periods.length && <CardContent className="p-8 text-center text-sm text-muted-foreground">No pay periods found.</CardContent>}</Card>
    <div className="mt-4 flex items-center gap-2 text-sm text-muted-foreground"><ExternalLink className="size-4" /> Release is available only when the period has ended and every entry is approved.</div>
  </div>
}
