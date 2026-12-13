import { useState } from "react"

import { Button } from "./Button"
import { useThing } from "./useThing"

export function Card() {
  const [open, setOpen] = useState(false)
  useThing()
  return (
    <div>
      <Button />
      <Button />
    </div>
  )
}

export const Panel = () => <Card />
